"""What every agent node needs: the tools, the free model chain, the prompts, and a few lookups."""

from __future__ import annotations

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
    sandbox_tables: dict[str, set[str]] = field(default_factory=dict)  # table/view (lower) -> columns (lower)
    control: object | None = None  # eai.control.ControlStore: action requests and approvals
    guard: object | None = None  # eai.guard.Guard: input, content and output checks

    @property
    def cfg(self):
        return self.settings.agents

    @property
    def sandbox_system(self) -> str:
        return self.settings.sandbox.system

    def prompt(self, name: str) -> str:
        return self.prompts[name].system(systems=", ".join(self.settings.systems()), sandbox_system=self.sandbox_system,
                                         max_tool_calls=self.cfg.max_tool_calls)

    def system_of(self, node_id: str) -> str | None:
        data = self.graph.graph.nodes.get(node_id)
        if not data:
            return None
        source = data.get("source")
        return next((s.system for s in self.settings.sources if s.name == source), source)

    def load_sandbox_catalog(self) -> None:
        db = self.settings.sandbox.database
        if not db.exists():
            return
        conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') "
                                                "AND name NOT LIKE 'sqlite_%'")]
            self.sandbox_tables = {n.lower(): {r[1].lower() for r in conn.execute(f'PRAGMA table_info("{n}")')}
                                   for n in names}
        finally:
            conn.close()

    async def ask(self, purpose: str, messages: list[dict], tools: list[dict] | None = None,
                  tool_choice: str = "auto", max_tokens: int | None = None) -> tuple[ChatTurn, dict]:
        """One model call through the free-only chain, recorded (which model served it, tokens, cost).
        max_tokens: more room for calls whose hidden reasoning is long (the verifier); free, only slower."""
        t0 = time.perf_counter()
        s = self.settings.llm
        limit = max(max_tokens or 0, s.max_tokens)
        if hasattr(self.llm, "chat"):
            turn = await self.llm.chat(messages, s.temperature, limit, tools, tool_choice)
        else:  # a client without tool calling (Ollama): plain completion
            turn = ChatTurn(await self.llm.complete(messages, s.temperature, limit), [], None)
        last = dict(getattr(self.llm, "last_call", {}) or {})
        record = {"purpose": purpose, "ms": int((time.perf_counter() - t0) * 1000),
                  **{k: last.get(k) for k in ("provider", "requested", "served_by", "served_by_verified_free", "usage",
                                              "cost_reported", "finish_reason", "truncated", "chain_position")}}
        return turn, record
