"""The agents' access to the MCP tools: per-role allowlists, model-facing schemas, and evidence handles.

Which agent may call which tool is decided here, in code, not by a prompt: a call outside the role's
list is refused without reaching the server. Only the Action agent holds the one write tool, and it
reaches the server only with a person's approval token. Every call passes the pre-tool hooks
(permission, budget) and the post-tool hooks (audit log); see `eai.control.hooks`.

Every passage a tool returns becomes evidence with a run-wide handle ([S1], [S2], ...), written into the
tool output the model sees (``"cite": "S3"``), so its citations can be checked like the C0 answers'.
A sandbox query result becomes citable evidence too (a passage of kind ``query_result``).
"""

from __future__ import annotations

import copy
import json
import time
from dataclasses import dataclass, field
from typing import Any

from fastmcp import Client, FastMCP
from fastmcp.client.transports import StreamableHttpTransport

from eai.control.hooks import PostHook, PreHook, ToolCall, permission_hook
from eai.mcp.common import parse_error
from eai.observability import operation

READ_TOOLS = ("search", "get_passage", "inspect_asset", "find_nodes", "get_node", "impact", "dependencies", "trace_lineage", "list_tables",
              "describe_table", "run_select")
WRITE_TOOLS = frozenset({"file_ticket"})
ROLE_TOOLS: dict[str, tuple[str, ...]] = {
    "code_analyst": ("search", "get_passage", "inspect_asset", "find_nodes", "get_node", "dependencies", "trace_lineage"),
    "data_analyst": ("search", "get_passage", "inspect_asset", "find_nodes", "get_node", "trace_lineage", "list_tables", "describe_table", "run_select"),
    "impact_analyst": ("find_nodes", "get_node", "impact", "dependencies", "trace_lineage", "search", "get_passage", "inspect_asset"),
    "single_agent": READ_TOOLS,  # the C1 baseline: every read tool, no write tool
    "single_agent_text": ("search", "get_passage"),  # experiment E4: no graph and no database, text only
    "action": ("get_passage", "list_tickets", "get_ticket", "file_ticket"),
}
assert all(not (WRITE_TOOLS & set(tools)) for role, tools in ROLE_TOOLS.items() if role != "action")

OUTPUT_CHARS = 3500  # tool output shown to a model, per call
GRAPH_OUTPUT_CHARS = 7000  # compact graph labels and citations, without repeated full paths


@dataclass
class ToolOutcome:
    tool: str
    args: dict
    ok: bool
    data: Any = None
    error: dict | None = None
    ms: int = 0
    cites: list[str] = field(default_factory=list)  # evidence handles this call produced or matched
    guard: list[dict] = field(default_factory=list)  # lines the content guard removed from the result

    def for_model(self) -> str:
        body = self.data if self.ok else {"error": self.error}
        if self.ok and self.tool == "inspect_asset":
            from eai.source_evidence import excerpt

            rows = []
            for i in body["items"]:
                row = {k: i.get(k) for k in ("name", "kind", "confidence", "cite", "via", "declaration", "usage")}
                if i.get("layer") == "code":
                    row["via"] = [{**e, "from": ".".join((e.get("from") or "").split(".")[-2:]),
                                   "to": ".".join((e.get("to") or "").split(".")[-2:])} for e in i["via"]]
                rows.append(row)
            available = max(150, min(900, (14000 - len(json.dumps(rows))) // max(1, len(rows))))
            for row, item in zip(rows, body["items"], strict=True):
                row["source_excerpt"] = excerpt(item.get("text", ""), body.get("focus", ""), available)
            return json.dumps({"items": rows, "total": body["total"],
                               "omitted": body["total"] - len(rows), "note": body["note"]}, ensure_ascii=False)
        text = json.dumps(body, ensure_ascii=False, default=str)
        if self.ok and self.tool in {"dependencies", "impact"} and len(text) > OUTPUT_CHARS:
            # Repeated source paths and multi-hop `via` lists can hide most of a graph result.
            # Keep citable labels/confidence as valid JSON, with explicit coverage limits.
            items = body.get("items", [])
            compact = {k: body[k] for k in ("node", "direction", "total", "truncated") if k in body}
            compact.update(items=[], returned=len(items), omitted=0,
                           detail="Graph dependency set, not an ordered call chain. Use find_nodes on a name for its ID; retain possible links as uncertain.")
            for item in items:
                row = {k: item.get(k) for k in ("name", "kind", "depth", "confidence", "cite")}
                compact["items"].append(row)
                candidate = json.dumps(compact, ensure_ascii=False, default=str)
                if len(candidate) > GRAPH_OUTPUT_CHARS - 100:
                    compact["items"].pop()
                    break
            compact["omitted"] = len(items) - len(compact["items"])
            return json.dumps(compact, ensure_ascii=False, default=str)
        return text if len(text) <= OUTPUT_CHARS else text[:OUTPUT_CHARS] + ' ... (cut; ask for less)"'

    def summary(self) -> str:
        if not self.ok:
            return f"error {self.error.get('code')}: {self.error.get('message')}"
        d = self.data
        if self.tool == "search":
            return f"{len(d['hits'])} passages"
        if self.tool in ("impact", "dependencies"):
            return f"{d['total']} objects reached"
        if self.tool == "run_select":
            return f"{d['row_count']} rows" + (" (more not shown)" if d["truncated"] else "")
        if self.tool == "list_tables":
            return f"{len(d['tables'])} tables and views"
        if isinstance(d, list):
            return f"{len(d)} items"
        return "ok"


def _simplify(schema: Any) -> Any:
    """A JSON schema small free models (and Gemini's function declarations) handle well: optional values
    become plain types, titles go."""
    if isinstance(schema, dict):
        any_of = schema.get("anyOf")
        if isinstance(any_of, list):
            rest = [s for s in any_of if s.get("type") != "null"]
            if len(rest) == 1:
                merged = {**{k: v for k, v in schema.items() if k != "anyOf"}, **rest[0]}
                return _simplify(merged)
        return {k: _simplify(v) for k, v in schema.items() if k not in ("title", "additionalProperties")}
    if isinstance(schema, list):
        return [_simplify(s) for s in schema]
    return schema


class Evidence:
    """The run's evidence register: passage ID -> passage fields plus its handle."""

    def __init__(self, existing: dict[str, dict] | None = None, lookup=None):
        self.items: dict[str, dict] = dict(existing or {})
        self.new: dict[str, dict] = {}
        self.lookup = lookup  # passage ID -> Passage, for passages only named by ID (graph nodes)

    def handle(self, pid: str, fields: dict | None = None, found_by: str = "") -> str | None:
        if pid in self.items:
            return self.items[pid]["handle"]
        if fields is None:
            p = self.lookup(pid) if self.lookup else None
            if p is None:
                return None
            fields = {"source": p.source, "path": p.path, "layer": p.layer, "kind": p.kind, "symbol": p.symbol,
                      "start_line": p.start_line, "end_line": p.end_line, "text": p.text[:1500]}
        entry = {"id": pid, "handle": f"S{len(self.items) + 1}", "found_by": found_by, **fields}
        self.items[pid] = entry
        self.new[pid] = entry
        return entry["handle"]


class ToolBox:
    """Calls the MCP tools for an agent role, through the pre-tool hooks (permission, budget) and the
    post-tool hooks (audit). Without a control store, only the permission hook runs."""

    def __init__(self, servers: dict[str, FastMCP | StreamableHttpTransport], pre_hooks: list[PreHook] | None = None,
                 post_hooks: list[PostHook] | None = None, guard=None):
        self.pre_hooks = pre_hooks if pre_hooks is not None else [permission_hook(ROLE_TOOLS, WRITE_TOOLS)]
        self.post_hooks = post_hooks or []
        self.guard = guard  # eai.guard.Guard: tool results are cleaned before any model reads them
        self.servers = servers
        self._where: dict[str, str] = {}
        self._schemas: dict[str, dict] = {}
        self.queries = 0  # sandbox query results registered, for their evidence IDs
        self.query_validator = None

    async def load(self) -> ToolBox:
        for name, server in self.servers.items():
            async with Client(server) as c:
                for t in await c.list_tools():
                    self._where[t.name] = name
                    self._schemas[t.name] = {"type": "function", "function": {
                        "name": t.name, "description": (t.description or "").strip()[:600],
                        "parameters": _simplify(copy.deepcopy(t.input_schema))}}
        return self

    def schemas(self, role: str) -> list[dict]:
        return [self._schemas[n] for n in ROLE_TOOLS[role] if n in self._schemas]

    async def call(self, role: str, name: str, args: dict, thread_id: str | None = None, *, question: str = "") -> ToolOutcome:
        with operation("tool", tool=name, role=role) as record:
            if not isinstance(args, dict):
                args = {}
                outcome = ToolOutcome(name, args, False, error={"code": "invalid_arguments",
                                                                "message": "Arguments must be an object."})
            else:
                outcome = None
            call = ToolCall(thread_id=thread_id, role=role, tool=name, args=args)
            if outcome is None:
                if name == "run_select" and self.query_validator:
                    from eai.sandbox import SandboxError

                    try:
                        self.query_validator(args.get("sql", ""), args.get("system"), question)
                    except SandboxError as exc:
                        outcome = ToolOutcome(name, args, False, error={"code": exc.code, "message": str(exc)})
            if outcome is None:
                for hook in self.pre_hooks:
                    denial = hook(call)
                    if denial is not None:
                        call.meta["denied_by"] = denial.hook
                        outcome = ToolOutcome(name, args, False, error={"code": denial.code, "message": denial.message,
                                                                        "hint": denial.hint})
                        break
            if outcome is None:
                outcome = await self._send(name, args)
                if outcome.ok and self.guard is not None:  # instructions hidden in a tool result never reach a model
                    found = []
                    outcome.data = self.guard.clean_data(outcome.data, found)
                    outcome.guard = [f.dict() for f in found]
            for post in self.post_hooks:
                post(call, outcome)
            if not outcome.ok:
                record.fail((outcome.error or {}).get("code", "tool_error"))
            return outcome

    async def _send(self, name: str, args: dict) -> ToolOutcome:
        t0 = time.perf_counter()
        if name not in self._where:
            return ToolOutcome(name, args, False, error={"code": "unknown_tool", "message": f"No tool '{name}'."})
        async with Client(self.servers[self._where[name]]) as c:
            res = await c.call_tool(name, args, raise_on_error=False)
        ms = int((time.perf_counter() - t0) * 1000)
        if res.is_error:
            text = res.content[0].text if res.content else "tool error"
            return ToolOutcome(name, args, False, error=parse_error(text), ms=ms)
        data = res.structured_content
        if isinstance(data, dict) and set(data) == {"result"}:
            data = data["result"]
        return ToolOutcome(name, args, True, data=data, ms=ms)

    def cite(self, outcome: ToolOutcome, evidence: Evidence, found_by: str) -> None:
        """Give every passage in a successful result its handle, in place, and note the handles."""
        if not outcome.ok:
            return
        d = outcome.data

        def mark(item: dict, pid: str | None, fields: dict | None = None) -> None:
            if pid and (h := evidence.handle(pid, fields, found_by)):
                item["cite"] = h
                outcome.cites.append(h)

        if outcome.tool == "search":
            for h in d["hits"]:
                mark(h, h["id"], {k: h[k] for k in ("source", "path", "layer", "kind", "symbol", "start_line",
                                                     "end_line")} | {"text": h["excerpt"]})
        elif outcome.tool == "get_passage":
            mark(d, d["id"], {k: d[k] for k in ("source", "path", "layer", "kind", "symbol", "start_line",
                                                 "end_line")} | {"text": d["text"][:4000]})
        elif outcome.tool == "inspect_asset":
            for item in d["items"]:
                if item.get("text"):
                    fields = {k: item[k] for k in ("source", "path", "layer", "kind", "symbol", "start_line", "end_line", "text")}
                    pid = item.get("passage_id")
                    if pid in evidence.items:
                        evidence.items[pid] = {**evidence.items[pid], **fields}
                        evidence.new[pid] = evidence.items[pid]
                    mark(item, pid, fields)
        elif outcome.tool == "find_nodes":
            for n in d:
                mark(n, n.get("passage_id"))
        elif outcome.tool == "get_node":
            mark(d, d.get("passage_id"))
        elif outcome.tool == "trace_lineage":
            for item in d["nodes"]:
                mark(item, item.get("passage_id"))
            for edge in d["edges"]:
                mark(edge, edge.get("evidence"))
        elif outcome.tool in ("impact", "dependencies"):
            for i in d["items"]:
                mark(i, i.get("passage_id"))
            # the walk itself is a fact too ("these N objects are reached"), citable as one piece of evidence
            listed = "; ".join(f"{i['name']} ({i['kind']}, {i['layer']}, {i['confidence']})" for i in d["items"][:60])
            mark(d, f"graph:{outcome.tool}:{d['node']}", {
                "source": "knowledge-graph", "path": "graph", "layer": "data", "kind": f"{outcome.tool}_walk",
                "symbol": d["node"], "start_line": 0, "end_line": 0,
                "walk_items": [{k: i.get(k) for k in ("name", "kind", "layer", "confidence", "cite")}
                               for i in d["items"][:60]], "walk_total": d["total"],
                "text": f"{outcome.tool} of {d['node']}: {d['total']} objects reached"
                        f"{' (first 60 listed)' if d['total'] > 60 else ''}: {listed}"[:4000]})
        elif outcome.tool == "list_tables":
            listed = "; ".join(f"{t['kind']} {t['name']} ({t['rows']} rows)" for t in d["tables"])
            mark(d, f"sandbox:catalog:{d['system']}", {
                "source": "data-sandbox", "path": "sandbox", "layer": "data", "kind": "catalog", "symbol": d["system"],
                "start_line": 0, "end_line": 0,
                "text": f"The {d['system']} sample database holds: {listed}"[:1500]})
        elif outcome.tool == "run_select":
            self.queries += 1
            preview = json.dumps({"columns": d["columns"], "rows": d["rows"][:20]}, default=str)
            mark(d, f"sandbox:query-{len(evidence.items) + 1}", {
                "source": "data-sandbox", "path": f"sandbox/{d.get('system', '')}", "layer": "data",
                "kind": "query_result", "symbol": d["executed_sql"][:200], "start_line": 0, "end_line": 0,
                "query_rows": d["rows"], "query_sql": outcome.args.get("sql", ""),
                "text": f"SQL ({d.get('system', '')}): {outcome.args.get('sql', '')}\nResult ({d['row_count']} rows"
                        f"{', more not shown' if d['truncated'] else ''}): {preview}"[:1500]})
        elif outcome.tool == "describe_table":
            preview = json.dumps({"columns": d["columns"], "sample_rows": d["sample_rows"]}, default=str)
            mark(d, f"sandbox:{d.get('system', '')}:table-{d['name']}", {
                "source": "data-sandbox", "path": f"sandbox/{d.get('system', '')}", "layer": "data",
                "kind": "table_profile",
                "symbol": d["name"], "start_line": 0, "end_line": 0,
                "text": f"{d['kind']} {d['name']}: {d['rows']} rows; {preview}"[:1500]})
