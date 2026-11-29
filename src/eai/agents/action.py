"""The Action agent: proposes a change ticket, waits for a person, then files exactly what was approved.

    propose ──► await_approval ──(interrupt: the run pauses; checkpointed, so it survives a restart)
                    │  a person approves, edits or rejects the request (API, web page or CLI), then the
                    │  run continues:
                    ├─ approved: the token is checked against the payload as stored now, and the
                    │            change desk checks it again before it files the ticket
                    ├─ edited:   the payload's hash changed, so any approval is void: wait again
                    └─ rejected: no ticket; the answer stands
"""

from __future__ import annotations

import re

from langgraph.types import interrupt
from pydantic import BaseModel, Field

from eai.agents.context import AgentContext, emit
from eai.agents.state import parse_model
from eai.agents.supervisor import STRUCTURED_TOKENS, TOOL_FACTS
from eai.control.approvals import ApprovalError
from eai.llm.client import LLMUnavailable
from eai.mcp.change_desk import TicketPayload

TOOL = "file_ticket"


class TicketText(BaseModel):
    title: str = Field(min_length=5, max_length=120)
    summary: str = Field(min_length=20, max_length=4000)
    priority: str = Field(pattern="^(low|medium|high)$")


# Names a ticket gives for tables and columns: dotted ("analytics.v_owner_contacts.owner_name") or written out
# ("the last_name column in analytics.v_owner_contacts"). A name the change creates is new, not wrong: the one
# after "to", "into", "as", "named", "add" or "new" ("rename owners.telephone to owners.phone_number").
_DOTTED = re.compile(r"\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*){1,3})\b")
_COLUMN_IN = re.compile(r"\b`?([A-Za-z_]\w*)`?\s+column\s+(?:in|of|on|from)\s+(?:the\s+)?`?([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)`?",
                        re.I)
_NEW_NAME = re.compile(r"\b(?:to|into|as|named|called|add|adds|adding|create|creates|new)\s+(?:an?\s+|the\s+)?"
                       r"(?:column\s+|table\s+|view\s+)?`?([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)`?", re.I)


def unknown_names(graph, text: str) -> list[str]:
    """Columns the text names on a table or view the graph knows, where the graph has no such column. Names of
    unknown tables are left alone: a dotted name can also be a Java class, a file or a URL."""
    g = graph.graph
    columns = {str(d.get("name") or "").lower() for _, d in g.nodes(data=True) if d.get("kind") == "column"}
    tables = {str(d.get("name") or "").lower() for _, d in g.nodes(data=True)
              if d.get("kind") in ("table", "view", "materialized_view")}

    def known(name: str, pool: set[str]) -> bool:
        name = name.lower()
        return any(x == name or x.endswith("." + name) for x in pool)

    new = {m.lower() for m in _NEW_NAME.findall(text)}
    found = [f"{table}.{col}" for col, table in _COLUMN_IN.findall(text)]
    found += [n for n in _DOTTED.findall(text) if n.count(".") >= 1]
    missing = []
    for name in found:
        if name.lower() in new or known(name, columns) or known(name, tables):
            continue
        table = name.rsplit(".", 1)[0]
        if known(table, tables):
            missing.append(name)
    return list(dict.fromkeys(missing))


def _known_columns(graph, table: str, limit: int = 12) -> list[str]:
    table = table.lower()
    names = [str(d.get("name")) for _, d in graph.graph.nodes(data=True)
             if d.get("kind") == "column" and str(d.get("name") or "").lower().rsplit(".", 1)[0].endswith(table)]
    return sorted(n.rsplit(".", 1)[-1] for n in names)[:limit]


async def propose_ticket(ctx: AgentContext, state: dict) -> tuple[dict, list[dict]]:
    """The ticket the Action agent proposes, from the verified answer; nothing is written yet."""
    answer = state.get("draft", "")
    calls: list[dict] = []
    text = TicketText(title=f"Change request: {state['question'][:100]}", summary=answer[:3800] or state["question"],
                      priority="medium")
    if ctx.llm is not None:
        messages = [{"role": "system", "content": ctx.prompt("action")},
                    {"role": "user", "content": f"Question: {state['question']}\n\nVerified answer:\n{answer[:6000]}"}]
        try:
            turn, record = await ctx.ask("ticket", messages, max_tokens=STRUCTURED_TOKENS)
            calls.append(record)
            parsed, _ = parse_model(TicketText, turn.content)
            text = parsed or text
            # Every table and column the ticket names must exist, or the approver is asked to change the wrong
            # thing ("the last_name column in analytics.v_owner_contacts", whose column is owner_name).
            missing = unknown_names(ctx.graph, f"{text.title}\n{text.summary}") if parsed else []
            if missing:
                hints = "; ".join(f"{m.rsplit('.', 1)[0]} has: {', '.join(_known_columns(ctx.graph, m.rsplit('.', 1)[0]))}"
                                  for m in missing)
                messages += [{"role": "assistant", "content": turn.content},
                             {"role": "user", "content": f"These names are not in the indexed estate: {', '.join(missing)}. "
                                                         f"{hints}. Rewrite the ticket naming only columns that exist, "
                                                         "in the same JSON format."}]
                turn, record = await ctx.ask("ticket", messages, max_tokens=STRUCTURED_TOKENS)
                calls.append(record)
                text = parse_model(TicketText, turn.content)[0] or text
        except LLMUnavailable:
            pass
    missing = unknown_names(ctx.graph, f"{text.title}\n{text.summary}")
    if missing:  # still there: the approver sees it before deciding
        note = f"\n\nCheck before approving: not found in the indexed estate: {', '.join(missing)}."
        text = TicketText(title=text.title, summary=(text.summary[:4000 - len(note)] + note), priority=text.priority)
    cited = [c["passage_id"] for c in state.get("verdict", {}).get("citations", {}).get("cited", [])]
    evidence = [p for p in cited if not p.startswith(TOOL_FACTS)] or \
        [e["id"] for e in state.get("evidence", {}).values() if not e["id"].startswith(TOOL_FACTS)][:5]
    affected = list(dict.fromkeys(i for f in state.get("findings", []) for i in f.get("facts", {}).get("impacted", [])))
    change, summary = change_plan(ctx, state, text.summary.strip())
    payload = TicketPayload(title=text.title.strip(), summary=summary, priority=text.priority,
                            affected=affected[:50], evidence=list(dict.fromkeys(evidence))[:50], change=change)
    return payload.approved_form(), calls


def change_plan(ctx: AgentContext, state: dict, summary: str) -> tuple[dict | None, str]:
    """A patch made by code when the person asked to rename a column to a named new column ("rename
    owners.telephone to phone_number"); it is part of what the approver approves. The question is the only source
    of the request: a model never chooses what to change."""
    from eai.changes import find_rename, plan_rename
    from eai.changes.rename import ChangeError, plan_summary

    asked = find_rename(state.get("question", ""))
    if not asked:
        return None, summary
    try:
        plan = plan_rename(ctx.settings, ctx.graph, *asked, systems=state.get("systems"))
    except ChangeError as exc:
        note = f"\n\nNo patch attached: {exc}"
        return None, summary[:4000 - len(note)] + note
    if not plan["files"]:
        note = "\n\nNo patch attached: no SQL or Java file needs this change."
        return None, summary[:4000 - len(note)] + note
    note = "\n\n" + plan_summary(plan)
    return plan, (summary[:max(20, 4000 - len(note))] + note)[:4000]


def _ticket_event(outcome, request_id: str) -> dict:
    return {"step": "action", "agent": "action", "tool": TOOL, "args": {"request_id": request_id},
            "ok": outcome.ok, "summary": outcome.summary(), "cites": [], "ms": outcome.ms}


async def await_approval(ctx: AgentContext, state: dict) -> dict:
    """One pass of the approval gate; returns the state update. Pauses (interrupt) while the request is
    pending; a pending request after a resume routes back here for a fresh pause."""
    thread = state["thread_id"]
    rid = state["approval"]["request_id"]
    req = ctx.control.get(rid)
    if req.status == "pending":
        interrupt({"request_id": rid, "tool": req.tool, "payload": req.payload, "payload_hash": req.payload_hash,
                   "status": req.status})
        req = ctx.control.get(rid)  # the control store, not the resume value, says what the person decided
    trace = {"node": "await_approval", "request": rid, "status": req.status}
    if req.status == "pending":
        emit("approval_waiting", request_id=rid, payload_hash=req.payload_hash)
        return {"approval": {"request_id": rid, "status": "pending"}, "trace": [trace]}
    if req.status == "rejected":
        ticket = {"rejected": True, "request_id": rid, "reason": req.reason}
        emit("ticket", **ticket)
        return {"approval": {"request_id": rid, "status": "rejected"}, "ticket": ticket, "trace": [trace]}
    if req.status == "applied":  # a resumed run that had already filed it
        return {"approval": {"request_id": rid, "status": "applied"}, "ticket": req.result, "trace": [trace]}
    try:
        token = ctx.control.check(rid)  # bound to the payload as stored now
    except ApprovalError as exc:
        emit("approval_refused", request_id=rid, code=exc.code, message=str(exc))
        return {"approval": {"request_id": rid, "status": "pending"},
                "trace": [{**trace, "status": "pending", "refused": exc.code}]}
    outcome = await ctx.toolbox.call("action", TOOL, {**req.payload, "approval": token,
                                                      "idempotency_key": f"{thread}:{rid}"}, thread)
    if not outcome.ok:  # the change desk checked the approval again and refused it
        ctx.control.refused(rid, outcome.error)
        emit("approval_refused", request_id=rid, **{k: outcome.error.get(k) for k in ("code", "message")})
        return {"approval": {"request_id": rid, "status": "pending"}, "tool_events": [_ticket_event(outcome, rid)],
                "trace": [{**trace, "status": "pending", "refused": outcome.error.get("code")}]}
    ctx.control.applied(rid, outcome.data)
    emit("ticket", **outcome.data)
    return {"approval": {"request_id": rid, "status": "applied"}, "ticket": outcome.data,
            "tool_events": [_ticket_event(outcome, rid)], "trace": [{**trace, "status": "applied",
                                                                     "ticket": outcome.data["id"]}]}
