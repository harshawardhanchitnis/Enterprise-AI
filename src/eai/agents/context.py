"""What every agent node needs: the tools, the free model chain, the prompts, and a few lookups."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from langgraph.config import get_stream_writer

from eai.agents.prompts import AgentPrompt
from eai.agents.toolbox import ToolBox
from eai.config import Settings
from eai.graph import GraphStore
from eai.llm.client import ChatTurn
from eai.models import Passage

log = logging.getLogger("eai.agents")

DOTTED = re.compile(r"(?<![\w.])([A-Za-z_]\w*(?:\.[A-Za-z_]\w*){1,2})(?![\w(])")
TICKED = re.compile(r"`([A-Za-z_][\w.]*)`")
_NOT_NAMES = {"e.g", "i.e", "etc"}


def object_names(*texts: str) -> list[str]:
    """Table, view, column and class names written in a question or goal: dotted names and `ticked` words."""
    out: list[str] = []
    for text in texts:
        for m in [*DOTTED.finditer(text or ""), *TICKED.finditer(text or "")]:
            name = m.group(1).strip(".")
            if name.lower() not in _NOT_NAMES and not name.lower().endswith((".java", ".sql", ".md", ".yml", ".yaml")) \
                    and name not in out:
                out.append(name)
    return out


def unavailable(exc: Exception) -> str:
    """Why no free model answered, short enough for a trace but keeping each model's reason (e.g. 429)."""
    return " ".join(str(exc).split())[:400]


def emit(event: str, **payload) -> None:
    """A progress event for whoever streams the run (the API's SSE stream, the CLI); no-op otherwise."""
    try:
        get_stream_writer()({"event": event, **payload})
    except Exception:  # not inside a streamed run
        pass


@dataclass
class AgentContext:
    settings: Settings
    toolbox: ToolBox
    llm: object | None  # a free-only client with chat(); None: every agent works by rules
    prompts: dict[str, AgentPrompt]
    graph: GraphStore
    lookup: Callable[[str], Passage | None]
    # system -> {table/view (lower) -> columns (lower)}, for each built sample database
    sandbox_catalogs: dict[str, dict[str, set[str]]] = field(default_factory=dict)
    control: object | None = None  # eai.control.ControlStore: action requests and approvals
    guard: object | None = None  # eai.guard.Guard: input, content and output checks
    data_answers: object | None = None  # eai.data_answers.DataAnswerService: the Data & BI Analyst's data steps
    use_knowledge_graph: bool = True
    # load statements (which tables fill which), parsed once; the link check confirms "X loads Y" with them
    lineage_of: Callable[[], dict] | None = None

    @property
    def cfg(self):
        return self.settings.agents

    @property
    def sandbox_system(self) -> str:
        """The systems with a sample database, for prompts: "petclinic" or "petclinic, wideworldimporters"."""
        return ", ".join(self.sandbox_catalogs) or self.settings.sandbox.system

    @property
    def sandbox_tables(self) -> dict[str, set[str]]:
        """Every sample database's tables and views together (lower-case name -> columns)."""
        out: dict[str, set[str]] = {}
        for tables in self.sandbox_catalogs.values():
            for name, cols in tables.items():
                out.setdefault(name, set()).update(cols)
        return out

    def prompt(self, name: str) -> str:
        return self.prompts[name].system(systems=", ".join(self.settings.systems()), sandbox_system=self.sandbox_system,
                                         max_tool_calls=self.cfg.max_tool_calls)

    def system_of(self, node_id: str) -> str | None:
        data = self.graph.graph.nodes.get(node_id)
        if not data:
            return None
        source = data.get("source")
        return next((s.system for s in self.settings.sources if s.name == source), source)

    def sandbox_for(self, node_id: str) -> str | None:
        """The built sample database that holds this graph node's database, if any. A sandbox lists the
        sources it copies (WideWorldImporters: the OLTP project, not the warehouse); without a list it
        covers its whole system."""
        data = self.graph.graph.nodes.get(node_id)
        if not data:
            return None
        source = data.get("source")
        system = self.system_of(node_id)
        for name, cfg in self.settings.sandboxes(built_only=True).items():
            if name in self.sandbox_catalogs and cfg.warehouse and source in cfg.warehouse["sources"]:
                # a warehouse object: held only if its table was copied (under its schema-prefixed name)
                parts = (data.get("name") or "").lower().split(".")
                obj = ".".join(parts[-3:-1] if data.get("kind") == "column" else parts[-2:])
                if obj in self._restored_warehouse(name):
                    return name
                continue
            if name not in self.sandbox_catalogs or not (source in cfg.sources if cfg.sources else name == system):
                continue
            if cfg.schemas:  # restored copy: only its schemas, minus what it left out on purpose
                parts = (data.get("name") or "").lower().split(".")
                obj = parts[-3:-1] if data.get("kind") == "column" else parts[-2:]
                schemas, left_out = self._restored(name)
                if len(obj) < 2 or obj[0] not in schemas or ".".join(obj) in left_out:
                    continue
            return name
        return None

    def _restored_warehouse(self, system: str) -> dict[str, str]:
        """A sandbox's copied warehouse tables: "schema.table" (lower case) -> its name in the sandbox."""
        cache = self.__dict__.setdefault("_warehouse_meta", {})
        if system not in cache:
            cfg = self.settings.sandboxes()[system]
            try:
                meta = json.loads(cfg.database.with_suffix(".json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = {}
            cache[system] = {k.lower(): v for k, v in ((meta.get("warehouse") or {}).get("qualified") or {}).items()}
        return cache[system]

    def _restored(self, system: str) -> tuple[set[str], set[str]]:
        """A restored sandbox's copied schemas and the objects it left out (from the JSON written beside it)."""
        cache = self.__dict__.setdefault("_restored_meta", {})
        if system not in cache:
            cfg = self.settings.sandboxes()[system]
            meta = {}
            try:
                meta = json.loads(cfg.database.with_suffix(".json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            cache[system] = ({s.lower() for s in cfg.schemas}, {x.lower() for x in meta.get("left_out", [])})
        return cache[system]

    def sandbox_sources(self) -> list[str]:
        boxes = self.settings.sandboxes(built_only=True)
        return [src for name in self.sandbox_catalogs for src in (boxes[name].sources or [name])] if boxes else []

    def load_sandbox_catalog(self) -> None:
        self.sandbox_catalogs = {}
        for system, cfg in self.settings.sandboxes(built_only=True).items():
            conn = sqlite3.connect(f"file:{cfg.database.as_posix()}?mode=ro", uri=True)
            try:
                names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') "
                                                    "AND name NOT LIKE 'sqlite_%'")]
                self.sandbox_catalogs[system] = {
                    n.lower(): {r[1].lower() for r in conn.execute(f'PRAGMA table_info("{n}")')} for n in names}
            finally:
                conn.close()

    async def ask(self, purpose: str, messages: list[dict], tools: list[dict] | None = None,
                  tool_choice: str = "auto", max_tokens: int | None = None) -> tuple[ChatTurn, dict]:
        """One model call through the free-only chain, recorded (which model served it, tokens, cost).
        max_tokens: more room for calls whose hidden reasoning is long (the verifier); free, only slower."""
        from eai.llm.client import PURPOSE

        t0 = time.perf_counter()
        s = self.settings.llm
        limit = max(max_tokens or 0, s.max_tokens)
        token = PURPOSE.set(purpose)
        try:
            if hasattr(self.llm, "chat"):
                turn = await self.llm.chat(messages, s.temperature, limit, tools, tool_choice)
            else:  # a client without tool calling (Ollama): plain completion
                turn = ChatTurn(await self.llm.complete(messages, s.temperature, limit), [], None)
        finally:
            PURPOSE.reset(token)
        last = dict(getattr(self.llm, "last_call", {}) or {})
        record = {"purpose": purpose, "ms": int((time.perf_counter() - t0) * 1000),
                  **{k: last.get(k) for k in ("provider", "requested", "served_by", "served_by_verified_free", "usage",
                                              "cost_reported", "finish_reason", "truncated", "chain_position")}}
        return turn, record
