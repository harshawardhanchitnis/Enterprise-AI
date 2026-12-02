"""The multi-agent workflow (C2) as a LangGraph state machine, checkpointed after every node.

    plan ─► specialist ─► check ─┬─► next specialist ...
     (supervisor)  (code / data / │   (graph vs database)
                    impact)       └─► replan ─► specialist ...   (when the tools disagree; at most 2)
    ... ─► synthesize ─► verify ─┬─► synthesize   (revise once, with the verifier's problems)
                                 ├─► propose ─► await_approval ─► finish   (a change ticket, if asked
                                 │                 ▲     │          and allowed: the run pauses until a
                                 │                 └─────┘          person approves, edits or rejects)
                                 └─► finish

Every node's result is saved by the checkpointer (SQLite locally, PostgreSQL in Docker) before the next
node starts (durability "sync"), so a run killed at any point resumes from its last finished node with
the same thread ID, and finished steps (and their tool and model calls) are not repeated.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, RetryPolicy

from eai.agents.action import await_approval, propose_ticket
from eai.agents.checks import cite_contradictions, describe, find_contradictions
from eai.agents.context import AgentContext, emit
from eai.agents.prompts import load_prompts
from eai.agents.specialists import work_step
from eai.agents.state import SPECIALISTS, AgentState, SpecialistFinding
from eai.agents.supervisor import DATA_WORDS, make_plan, make_replan, verify, write_answer
from eai.agents.toolbox import ROLE_TOOLS, WRITE_TOOLS, Evidence, ToolBox
from eai.answer.citations import handles_in

RECURSION_LIMIT = 60


def current_step(state: dict) -> dict | None:
    return next((s for s in state.get("plan", []) if s["status"] == "pending"), None)


def _key(c: dict) -> str:
    return f"{c['kind']}:{c['subject'].lower()}"


def cost_summary(calls: list[dict]) -> dict:
    reported = [c["usage"].get("cost") for c in calls if c.get("cost_reported") and c.get("usage")]
    return {"model_calls": len(calls), "calls_with_reported_cost": len(reported),
            "reported_cost_total": sum(float(x or 0) for x in reported) if reported else None,
            "calls_without_cost_information": len(calls) - len(reported),
            "served_by": sorted({c.get("served_by") or c.get("requested") or "?" for c in calls})}


def _same_step(s: dict) -> tuple[str, str]:
    return s["agent"], " ".join(s["goal"].lower().rstrip(".").split())


def merge_replan(plan: list[dict], add: list[dict], dropped: set[str], n: int) -> tuple[list[dict], list[dict], set[str]]:
    """The plan after replan n: finished steps, the new steps, the remaining ones, then the dropped ones.
    A new step identical to one already planned or done is left out (a model once re-added the pending
    step it was replanning around, and the same graph walk ran twice)."""
    seen = {_same_step(s) for s in plan if s["id"] not in dropped and s["status"] != "dropped"}
    new_steps = []
    for s in add:
        if _same_step(s) not in seen:
            seen.add(_same_step(s))
            new_steps.append({"id": f"r{n}.{len(new_steps) + 1}", "agent": s["agent"], "goal": s["goal"],
                              "status": "pending"})
    done = [s for s in plan if s["status"] != "pending"]
    rest = [s for s in plan if s["status"] == "pending" and s["id"] not in dropped]
    return done + new_steps + rest + [dict(s, status="dropped") for s in plan if s["id"] in dropped], new_steps, dropped


EVIDENCE_FIELDS = ("handle", "id", "source", "path", "layer", "kind", "symbol", "start_line", "end_line", "text")


def cited_evidence(state: dict) -> list[dict]:
    """The evidence behind each handle the answer cites, in citation order. Query results, graph walks and
    the database catalog are not indexed passages, so their text travels with the answer."""
    by_handle = {e["handle"]: e for e in state.get("evidence", {}).values()}
    cited = [c["handle"] for c in state.get("verdict", {}).get("citations", {}).get("cited", [])]
    return [{k: by_handle[h].get(k) for k in EVIDENCE_FIELDS} for h in cited if h in by_handle]


WITHHELD = ("I cannot answer this reliably from the available evidence. "
            "The generated draft failed its source checks and was withheld. "
            "The verification details explain what could not be confirmed.")


def build_answer(state: dict) -> dict:
    """The verified draft; or, when its last check failed, the draft without the statements the checks could
    not confirm (marked as such); or, when nothing cited is left, no answer."""
    from eai.answer.claims import strip_quotes
    from eai.answer.confirmed import keep_confirmed

    verdict = state.get("verdict", {})
    draft = state.get("draft", "")
    verified = bool(verdict.get("passed"))
    removed = 0
    if verified:
        text = strip_quotes(draft).strip()  # the hidden quotes were for the checks, not the reader
        removed = verdict.get("removed_before_verify", 0)  # statements dropped before the passing re-check
    else:
        known = {e["handle"] for e in state.get("evidence", {}).values()}
        from eai.answer.claims import LINK_PROBLEM

        # serious findings remove their sentences; of the advisory notes only unconfirmed links act (a marked link)
        links = [n for n in verdict.get("notes", []) if n.startswith(LINK_PROBLEM)]
        text, removed = keep_confirmed(draft, verdict.get("problems", []) + links, known)
    withheld = text is None
    if withheld:
        text = WITHHELD
    return {"text": text, "verified": verified, "withheld": withheld, "partial": not verified and not withheld,
            "removed_statements": removed, "draft": None if verified else strip_quotes(draft),
            "problems": verdict.get("problems", []), "notes": verdict.get("notes", []),
            "checked_by": verdict.get("checked_by", []), "citations": verdict.get("citations", {}),
            "evidence": cited_evidence(state), "evidence_found": len(state.get("evidence", {})),
            "contradictions": state.get("contradictions", []), "replans": state.get("replans", 0),
            "plan": state.get("plan", []), "plan_source": state.get("plan_source"),
            "tool_calls": len(state.get("tool_events", [])), "ticket": state.get("ticket"),
            "approval": state.get("approval"), "llm": cost_summary(state.get("llm_calls", []))}


PRUNE_ROUNDS = 2  # a re-check that still finds unconfirmed statements gets one more pass of the same rule


async def prune_and_reverify(ctx: AgentContext, state: dict, verdict: dict) -> dict | None:
    """The last draft failed and no revision is left: drop the statements the checks could not confirm, then
    check what remains in full (code checks and the model verifier). When that check finds more statements it
    cannot confirm, those are dropped too and the rest is checked once more (PRUNE_ROUNDS passes in all). Only a
    draft that passes a full check counts as verified, and the answer says how many statements were removed in all.
    None when nothing was removed or nothing cited is left."""
    from eai.answer.claims import LINK_PROBLEM
    from eai.answer.confirmed import NOTE, keep_confirmed

    def note(n: int) -> str:
        return NOTE.format(n=n, s="" if n == 1 else "s", them="it" if n == 1 else "them")

    known = {e["handle"] for e in state.get("evidence", {}).values()}
    draft, current, total, calls, trace = state.get("draft", ""), verdict, 0, [], []
    for _ in range(PRUNE_ROUNDS):
        links = [n for n in current.get("notes", []) if n.startswith(LINK_PROBLEM)]
        text, removed = keep_confirmed(draft, current.get("problems", []) + links, known)
        if not text or not removed:
            break
        total += removed
        checked = text.replace(note(removed), "").rstrip()  # the reader's note is not a claim; check the statements
        second, more = await verify(ctx, {**state, "draft": checked})
        calls += more
        second["revise"] = False
        second["removed_before_verify"] = total
        emit("verify", passed=second["passed"], problems=second["problems"], checked_by=second["checked_by"],
             revise=False, pruned=removed)
        trace.append({"node": "verify", "pruned": removed, "passed": second["passed"], "problems": second["problems"]})
        if second["passed"]:
            body, _, sources = checked.rpartition("\n\nSources: ")
            final = (f"{body.rstrip()}\n\n{note(total)}\n\nSources: {sources}" if body
                     else f"{checked}\n\n{note(total)}")
            return {"draft": final, "verdict": second, "llm_calls": calls, "trace": trace}
        draft, current = checked, second
    if not trace:
        return None
    return {"llm_calls": calls, "trace": trace}  # keep the first verdict: its problems removed the statements


SEED_HITS = 6
SEED_CHARS = 1500
WEB_APP = re.compile(r"\bweb (?:app|application|form|page|ui)\b|\bweb app's\b", re.I)
API_WORDS = re.compile(r"\b(?:rest|api|openapi|endpoint|swagger)\b", re.I)


async def seed_search(ctx: AgentContext, state: dict) -> tuple[Evidence, list[dict], str]:
    """One search for the whole question before anything is planned (no model call). Its passages get the
    first handles, so the planner routes by what the sources hold, every specialist starts from them, and the
    writer always has the passages a plain retrieve-and-answer would have had."""
    from eai.source_evidence import excerpt

    question, systems = state["question"], state.get("systems")
    seed = Evidence(state.get("evidence", {}), ctx.lookup)
    if "search" not in ctx.toolbox._schemas:
        return seed, [], ""
    # "The web app" and "the REST API" are different applications of one system: a question naming only the web
    # app does not start from the API spec (which otherwise outranks the controllers for words like "owner").
    web_only = bool(WEB_APP.search(question)) and not API_WORDS.search(question)
    args = {"query": question[:500], "top_k": SEED_HITS * (2 if web_only else 1),
            **({"systems": systems} if systems else {})}
    outcome = await ctx.toolbox.call("code_analyst", "search", args, state.get("thread_id"), question=question)
    if outcome.ok and web_only:
        outcome.data["hits"] = [h for h in outcome.data["hits"] if h.get("layer") != "api"][:SEED_HITS]
    ctx.toolbox.cite(outcome, seed, "search")
    if not outcome.ok:
        return seed, [], ""
    lines = []
    for hit in outcome.data["hits"]:
        entry = seed.items.get(hit["id"])
        passage = ctx.lookup(hit["id"])
        if entry is None:
            continue
        if passage is not None:  # the whole passage, focused on the question, not the 600-character excerpt
            entry["text"] = excerpt(passage.text, question, SEED_CHARS)
        lines.append(f"- [{entry['handle']}] `{hit['symbol']}` ({hit['layer']} {hit['kind']}, {hit['path']} "
                     f"lines {hit['start_line']}-{hit['end_line']})")
    lines += _parent_passages(ctx, seed, outcome.data["hits"], question)
    lines += _callee_passages(ctx, seed, outcome.data["hits"], question)
    event = {"step": "p0", "agent": "search", "tool": "search", "args": args, "ok": outcome.ok,
             "summary": outcome.summary(), "cites": outcome.cites, "ms": outcome.ms}
    emit("tool_result", **event)
    return seed, [event], "\n".join(lines)


def _callee_passages(ctx: AgentContext, seed, hits: list[dict], question: str, limit: int = 2) -> list[str]:
    """A method among the top hits that calls a method whose name is made of the question's own words ("is a pet
    new" -> isNew): that callee's passage is added, as behaviour often lives one call away (Owner.addPet asks
    BaseEntity.isNew) and the callee's short text ranks low."""
    from eai.source_evidence import terms

    if ctx.graph is None:
        return []
    g = ctx.graph.graph
    wanted = {w for w in terms(question) if len(w) >= 3}
    out = []
    for hit in hits[:4]:
        nid = hit.get("node_id")
        kind = g.nodes[nid].get("kind") if nid in g else None
        if kind == "template":
            # A template's ${vet.specialties} is a call to the getter, where the behaviour lives (sorting).
            for _, field, data in g.out_edges(nid, data=True):
                name = (g.nodes[field].get("name") or "").split(".")[-1]
                if data.get("type") != "uses" or g.nodes[field].get("kind") != "field" or name.lower() not in wanted:
                    continue
                getter = field.replace("code:field:", "code:method:", 1).rsplit(".", 1)
                getter = f"{getter[0]}.get{name[:1].upper()}{name[1:]}"
                pid = g.nodes[getter].get("passage_id") if getter in g else None
                if pid and pid not in seed.items and len(out) < limit and (handle := seed.handle(pid, found_by="search")):
                    passage = ctx.lookup(pid)
                    out.append(f"- [{handle}] `{passage.symbol}` ({passage.layer} {passage.kind}, {passage.path} "
                               f"lines {passage.start_line}-{passage.end_line}; read by `{hit['symbol']}`)")
            continue
        if kind != "method":
            continue
        for _, callee, data in g.out_edges(nid, data=True):
            if data.get("type") != "calls" or len(out) >= limit:
                continue
            short = (g.nodes[callee].get("name") or "").split(".")[-1].split("~")[0]
            words = {w.lower() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", short)
                     if len(w) >= 3} - {"get", "set", "has", "find", "load", "add"}
            pid = g.nodes[callee].get("passage_id")
            if not words or not words <= wanted or not pid or pid in seed.items:
                continue
            handle = seed.handle(pid, found_by="search")
            passage = ctx.lookup(pid)
            if handle and passage is not None:
                out.append(f"- [{handle}] `{passage.symbol}` ({passage.layer} {passage.kind}, {passage.path} lines "
                           f"{passage.start_line}-{passage.end_line}; called by `{hit['symbol']}`)")
    return out


def _parent_passages(ctx: AgentContext, seed, hits: list[dict], question: str, limit: int = 2) -> list[str]:
    """When two or more hits are parts of one thing (containers of one SSIS package, methods of one class), add
    that thing's own passage: its summary (the package's steps in order, the class's fields) answers questions
    about the whole that no single part does, and it often ranks below its parts."""
    from eai.source_evidence import excerpt

    if ctx.graph is None:
        return []
    g = ctx.graph.graph
    counts: dict[str, int] = {}
    for hit in hits:
        nid = hit.get("node_id")
        if not nid or nid not in g:
            continue
        for parent, _, data in g.in_edges(nid, data=True):
            if data.get("type") == "contains":
                counts[parent] = counts.get(parent, 0) + 1
    out = []
    for parent, n in sorted(counts.items(), key=lambda kv: -kv[1])[:limit]:
        pid = g.nodes[parent].get("passage_id")
        if n < 2 or not pid or pid in seed.items:
            continue
        handle = seed.handle(pid, found_by="search")
        passage = ctx.lookup(pid)
        if handle is None or passage is None:
            continue
        seed.items[pid]["text"] = excerpt(passage.text, question, SEED_CHARS)
        out.append(f"- [{handle}] `{passage.symbol}` ({passage.layer} {passage.kind}, {passage.path} lines "
                   f"{passage.start_line}-{passage.end_line}; contains {n} of the passages above)")
    return out


def build_graph(ctx: AgentContext, checkpointer=None):
    async def plan_node(state: AgentState) -> dict:
        seed, events, seed_text = await seed_search(ctx, state)
        plan, how, calls = await make_plan(ctx, state["question"], state.get("systems"), state.get("allow_actions", False),
                                           state.get("background", ""), seed_text)
        chosen = list(plan.steps)
        if len(chosen) > 1 and not DATA_WORDS.search(state["question"]):
            # A question that asks for no rows, counts or values gets no sample-database step beside the others:
            # such a step only reports what the copy lacks, and the writer then doubted sound source evidence.
            kept = [s for s in chosen if s.agent != "data_analyst"]
            if kept and len(kept) < len(chosen):
                chosen, how = kept, how + "; sample-database step dropped (the question asks for no data)"
        steps = [{"id": f"p{i}", "agent": s.agent, "goal": s.goal, "status": "pending"} for i, s in enumerate(chosen, 1)]
        emit("plan", steps=steps, source=how, draft_ticket=plan.draft_ticket, rationale=plan.rationale)
        return {"plan": steps, "plan_source": how, "draft_ticket": plan.draft_ticket, "replans": 0, "revisions": 0,
                "seed": seed_text, "evidence": seed.new, "tool_events": events,
                "llm_calls": calls, "trace": [{"node": "plan", "how": how, "seed": seed_text,
                                               "steps": [f"{s['id']} {s['agent']}: {s['goal']}" for s in steps]}]}

    def specialist(role: str):
        async def node(state: AgentState) -> dict:
            step = current_step(state)
            emit("step", step=step["id"], agent=role, goal=step["goal"])
            prior = "\n".join(f"- {f['agent']}: {f['text'][:600]}" for f in state.get("findings", []))
            if state.get("seed"):
                prior = (f"A search for the whole question found these passages. Open the relevant ones with "
                         f"get_passage or inspect_asset, giving the handle as the id (for example S2), and cite them "
                         f"by their handles:\n{state['seed']}" + (f"\n{prior}" if prior else ""))
            run, text, how = await work_step(ctx, role, step["id"], state["question"], step["goal"], prior,
                                             state.get("systems"), state.get("evidence", {}), state.get("thread_id"))
            handles = {e["handle"] for e in run.evidence.items.values()}
            cites = [h for h in handles_in(text) if h in handles]
            finding = SpecialistFinding(step=step["id"], agent=role, goal=step["goal"], text=text, cites=cites,
                                         facts=run.facts(), how=how).model_dump()
            emit("finding", step=step["id"], agent=role, text=text, cites=cites, how=how)
            plan = [dict(s, status="done") if s["id"] == step["id"] else s for s in state["plan"]]
            return {"findings": [finding], "evidence": run.evidence.new, "tool_events": run.events,
                    "llm_calls": run.calls, "plan": plan,
                    "trace": [{"node": role, "step": step["id"], "how": how,
                               "tools": [f"{e['tool']}: {e['summary']}" for e in run.events]}]}
        return node

    async def check_node(state: AgentState) -> dict:
        finding = state["findings"][-1]
        new = find_contradictions(ctx, state, finding) if ctx.use_knowledge_graph else []
        evidence = cite_contradictions(ctx, state, new)
        for c in new:
            emit("contradiction", **c)
        return {"contradictions": new, "evidence": evidence,
                "trace": [{"node": "check", "step": finding["step"], "contradictions": [describe(c) for c in new]}]}

    def pending_contradictions(state: dict) -> list[dict]:
        done = set(state.get("addressed", []))
        return [c for c in state.get("contradictions", []) if _key(c) not in done]

    def next_step(state: AgentState) -> str:
        step = current_step(state)
        return step["agent"] if step else "synthesize"

    def after_check(state: AgentState) -> str:
        if pending_contradictions(state) and state.get("replans", 0) < ctx.cfg.max_replans:
            return "replan"
        return next_step(state)

    async def replan_node(state: AgentState) -> dict:
        pending = pending_contradictions(state)
        add, drop, how, calls = await make_replan(ctx, state, pending)
        n = state.get("replans", 0) + 1
        plan, new_steps, dropped = merge_replan(state["plan"], add, {d["id"] for d in drop}, n)
        emit("replan", reason=[describe(c) for c in pending], added=new_steps, dropped=sorted(dropped), how=how)
        return {"plan": plan, "replans": n, "addressed": [_key(c) for c in pending], "llm_calls": calls,
                "trace": [{"node": "replan", "how": how, "because": [describe(c) for c in pending],
                           "added": [f"{s['id']} {s['agent']}: {s['goal']}" for s in new_steps],
                           "dropped": sorted(dropped)}]}

    async def synthesize_node(state: AgentState) -> dict:
        text, how, calls = await write_answer(ctx, state)
        trace = {"node": "synthesize", "how": how, "revision": state.get("revisions", 0)}
        if ctx.guard is not None:  # secrets, links from nowhere, a repeated system prompt
            out = ctx.guard.check_output(text, [e.get("text") or "" for e in state.get("evidence", {}).values()])
            if out.findings:
                trace["guard"] = [f.dict() for f in out.findings]
                emit("guard", stage="output", findings=trace["guard"], withheld=out.withheld)
            text = out.text
        emit("draft", how=how, revision=state.get("revisions", 0))
        return {"draft": text, "llm_calls": calls, "trace": [trace]}

    async def verify_node(state: AgentState) -> dict:
        verdict, calls = await verify(ctx, state)
        revisions = state.get("revisions", 0)
        verdict["revise"] = not verdict["passed"] and revisions < ctx.cfg.max_revisions
        emit("verify", passed=verdict["passed"], problems=verdict["problems"], checked_by=verdict["checked_by"],
             revise=verdict["revise"])
        update = {"verdict": verdict, "llm_calls": calls,
                  "trace": [{"node": "verify", "passed": verdict["passed"], "problems": verdict["problems"]}]}
        if verdict["revise"]:
            update["revisions"] = revisions + 1
        elif not verdict["passed"]:
            pruned = await prune_and_reverify(ctx, state, verdict)
            if pruned is not None:
                update.update(pruned, llm_calls=calls + pruned["llm_calls"],
                              trace=update["trace"] + pruned["trace"])
        return update


    def after_verify(state: AgentState) -> str:
        verdict = state.get("verdict", {})
        if verdict.get("revise"):
            return "synthesize"
        if verdict.get("passed") and state.get("draft_ticket") and state.get("allow_actions"):
            return "propose"
        return "finish"

    async def propose_node(state: AgentState) -> dict:
        payload, calls = await propose_ticket(ctx, state)
        thread = state["thread_id"]
        req = ctx.control.propose(thread, "file_ticket", payload, key=f"{thread}:ticket", actor="action-agent",
                                  requested_by=state.get("requested_by"))
        emit("approval", **req.public())
        return {"approval": {"request_id": req.id, "status": req.status}, "llm_calls": calls,
                "trace": [{"node": "propose", "request": req.id, "payload_hash": req.payload_hash[:12]}]}

    async def approval_node(state: AgentState) -> dict:
        return await await_approval(ctx, state)

    def after_approval(state: AgentState) -> str:
        return "await_approval" if state["approval"]["status"] == "pending" else "finish"

    async def finish_node(state: AgentState) -> dict:
        answer = build_answer(state)
        emit("answer", **answer)
        return {"answer": answer, "trace": [{"node": "finish", "verified": answer["verified"]}]}

    g = StateGraph(AgentState)
    g.add_node("plan", plan_node)
    transient = RetryPolicy(max_attempts=2, retry_on=(ConnectionError, TimeoutError))
    for role in SPECIALISTS:
        g.add_node(role, specialist(role), retry_policy=transient)
    g.add_node("check", check_node)
    g.add_node("replan", replan_node)
    g.add_node("synthesize", synthesize_node)
    g.add_node("verify", verify_node)
    g.add_node("propose", propose_node)
    g.add_node("await_approval", approval_node)
    g.add_node("finish", finish_node)

    routes = {**{r: r for r in SPECIALISTS}, "synthesize": "synthesize"}
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", next_step, routes)
    for role in SPECIALISTS:
        g.add_edge(role, "check")
    g.add_conditional_edges("check", after_check, {**routes, "replan": "replan"})
    g.add_conditional_edges("replan", next_step, routes)
    g.add_edge("synthesize", "verify")
    g.add_conditional_edges("verify", after_verify, {"synthesize": "synthesize", "propose": "propose", "finish": "finish"})
    g.add_edge("propose", "await_approval")
    g.add_conditional_edges("await_approval", after_approval, {"await_approval": "await_approval", "finish": "finish"})
    g.add_edge("finish", END)
    return g.compile(checkpointer=checkpointer, name="enterprise-ai-team")


# ------------------------------------------------------------------------------------------------ checkpoints

@asynccontextmanager
async def open_checkpointer(url: str):
    """sqlite:///path (local), postgresql://... (Docker), or memory (tests)."""
    if url == "memory":
        from langgraph.checkpoint.memory import InMemorySaver

        yield InMemorySaver()
    elif url.startswith("sqlite:///"):
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

        path = Path(url.removeprefix("sqlite:///"))
        path.parent.mkdir(parents=True, exist_ok=True)
        async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
            yield saver
    elif url.startswith(("postgresql", "postgres:")):
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        async with AsyncPostgresSaver.from_conn_string(url.replace("+psycopg", "", 1)) as saver:
            await saver.setup()
            yield saver
    else:
        raise ValueError(f"Unsupported checkpoint store '{url}': use sqlite:///..., postgresql://... or memory.")


# ------------------------------------------------------------------------------------------------ service

class ThreadError(ValueError):
    pass


class AgentService:
    """Runs, streams and resumes the workflow; one per process, sharing the runtime's model chain."""

    def __init__(self, ctx: AgentContext, graph):
        self.ctx = ctx
        self.graph = graph

    @classmethod
    @asynccontextmanager
    async def open(cls, settings, runtime, llm="runtime", checkpoints: str | None = None, hooks: bool = True,
                   use_knowledge_graph: bool = True):
        """hooks=False drops the pre-tool hooks (permission, budget, data access): only for the red-team
        runner's "defences off" profile, never for a real deployment."""
        from eai.control import ApprovalSigner, ControlStore
        from eai.control.hooks import audit_hook, budget_hook, data_role_hook, permission_hook
        from eai.mcp import build_servers

        cfg = settings.agents
        control = ControlStore(cfg.control_db, ApprovalSigner.from_key_file(cfg.approval_key))
        pre = [permission_hook(ROLE_TOOLS, WRITE_TOOLS),
               budget_hook(control, cfg.max_tool_calls_per_run, cfg.max_queries_per_run), data_role_hook(control)] if hooks else []
        guard = getattr(runtime, "guard", None)
        servers = build_servers(settings, runtime, remote=use_knowledge_graph and hooks)
        knowledge_graph = runtime.graph
        if not use_knowledge_graph:
            from eai.graph import GraphStore
            from eai.mcp import knowledge_search

            servers.pop("knowledge-graph")
            servers["knowledge-search"] = knowledge_search.build(runtime, include_graph_ids=False)
            knowledge_graph = GraphStore("sqlite:///:memory:")
        toolbox = await ToolBox(servers, pre, [audit_hook(control)], guard).load()
        prompts = load_prompts(settings.agents.prompts)
        lookup = runtime.store.by_id.get
        if guard is not None:
            guard.protect(*(p.system() for p in prompts.values()))

            def lookup(pid, _get=runtime.store.by_id.get):  # passages reached through the graph, cleaned too
                p = _get(pid)
                return guard.clean_passage(p)[0] if p is not None else None
        ctx = AgentContext(settings=settings, toolbox=toolbox,
                           llm=runtime.answers.llm if llm == "runtime" else llm,
                           prompts=prompts, graph=knowledge_graph, lookup=lookup, control=control, guard=guard,
                           use_knowledge_graph=use_knowledge_graph,
                           lineage_of=runtime.answers.lineage if use_knowledge_graph else None)
        ctx.load_sandbox_catalog()
        from eai.data_answers import DataAnswerService

        ctx.data_answers = DataAnswerService(settings, ctx.llm, knowledge_graph, settings.agents.prompts)
        toolbox.query_validator = ctx.data_answers.validate_query
        try:
            async with open_checkpointer(checkpoints or settings.agents.checkpoints) as saver:
                yield cls(ctx, build_graph(ctx, saver))
        finally:
            if not use_knowledge_graph:
                knowledge_graph.engine.dispose()

    @staticmethod
    def config(thread_id: str) -> dict:
        return {"configurable": {"thread_id": thread_id}, "recursion_limit": RECURSION_LIMIT}

    async def stream(self, question: str | None = None, systems: list[str] | None = None, allow_actions: bool = False,
                     thread_id: str | None = None, resume: bool = False, user=None,
                     background: str = "") -> AsyncIterator[dict]:
        """Progress events, then {"event": "done", ...}. resume=True continues the thread where it stopped."""
        thread_id = thread_id or uuid.uuid4().hex[:12]
        config = self.config(thread_id)
        snapshot = await self.graph.aget_state(config)
        if resume:
            if not snapshot.values:
                raise ThreadError(f"No run with thread ID '{thread_id}' to resume.")
            if not snapshot.next:
                yield {"event": "done", "thread_id": thread_id, "resumed": True, "already_finished": True,
                       "answer": snapshot.values.get("answer")}
                return
            # paused for a person's decision: continue; the approval node reads the decision from the control store
            inputs = Command(resume={"continue": True}) if getattr(snapshot, "interrupts", ()) else None
        else:
            if snapshot.values:
                raise ThreadError(f"Thread ID '{thread_id}' is already used; resume it or start a new one.")
            if self.ctx.guard is not None:  # refused before planning or any model call
                verdict = self.ctx.guard.check_input(question or "")
                if not verdict.allowed:
                    findings = [f.dict() for f in verdict.findings]
                    yield {"event": "guard", "stage": "input", "blocked": True, "findings": findings}
                    yield {"event": "done", "thread_id": None, "resumed": False, "blocked": True,
                           "message": verdict.message, "answer": None, "next": []}
                    return
            try:
                self.ctx.settings.sources_for(systems)
            except KeyError as exc:
                raise ThreadError(str(exc.args[0])) from exc
            inputs = {"question": question, "systems": systems or None, "allow_actions": bool(allow_actions),
                      "thread_id": thread_id, "requested_by": user.username if user else None,
                      "background": background}
            if user is not None:  # the data-access hook and separation of duties need to know who started it
                self.ctx.control.record_run(thread_id, user.username, user.roles)
        yield {"event": "start", "thread_id": thread_id, "resumed": resume,
               "next": list(snapshot.next) if resume else ["plan"]}
        async for mode, data in self.graph.astream(inputs, config, stream_mode=["custom", "updates"], durability="sync"):
            if mode == "custom":
                yield data
            else:
                for node, update in data.items():
                    if node == "__interrupt__":  # paused: a person must approve, edit or reject
                        for pause in update:
                            yield {"event": "approval_required", **pause.value}
                    else:
                        yield {"event": "node_done", "node": node}
        final = await self.graph.aget_state(config)
        waiting = [i.value for i in getattr(final, "interrupts", ())]
        yield {"event": "done", "thread_id": thread_id, "resumed": resume, "answer": final.values.get("answer"),
               "waiting_for_approval": waiting[0] if waiting else None, "next": list(final.next)}

    async def run(self, question: str, systems=None, allow_actions: bool = False, thread_id: str | None = None,
                  user=None) -> dict:
        events = [e async for e in self.stream(question, systems, allow_actions, thread_id, user=user)]
        return await self.values(events[-1]["thread_id"])

    async def resume(self, thread_id: str) -> dict:
        [e async for e in self.stream(thread_id=thread_id, resume=True)]
        return await self.values(thread_id)

    async def forget_runs(self, username: str) -> int:
        """Delete the saved state of every run the user started ("forget me")."""
        threads = self.ctx.control.threads_of(username)
        for thread in threads:
            await self.graph.checkpointer.adelete_thread(thread)
        self.ctx.control.forget_runs(username)
        return len(threads)

    async def values(self, thread_id: str) -> dict:
        snap = await self.graph.aget_state(self.config(thread_id))
        return {**snap.values, "next": list(snap.next)}


def mermaid(graph) -> str:
    return graph.get_graph().draw_mermaid()
