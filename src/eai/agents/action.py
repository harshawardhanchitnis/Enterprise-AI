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
        except LLMUnavailable:
            pass
    cited = [c["passage_id"] for c in state.get("verdict", {}).get("citations", {}).get("cited", [])]
    evidence = [p for p in cited if not p.startswith(TOOL_FACTS)] or \
        [e["id"] for e in state.get("evidence", {}).values() if not e["id"].startswith(TOOL_FACTS)][:5]
    affected = list(dict.fromkeys(i for f in state.get("findings", []) for i in f.get("facts", {}).get("impacted", [])))
    payload = TicketPayload(title=text.title.strip(), summary=text.summary.strip(), priority=text.priority,
                            affected=affected[:50], evidence=list(dict.fromkeys(evidence))[:50])
    return payload.model_dump(), calls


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
