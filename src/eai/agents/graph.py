"""The multi-agent workflow (C2) as a LangGraph state machine, checkpointed after every node.

    plan ─► specialist ─► check ─┬─► next specialist ...
     (supervisor)  (code / data / │   (graph vs database)
                    impact)       └─► replan ─► specialist ...   (when the tools disagree; at most 2)
    ... ─► synthesize ─► verify ─┬─► synthesize   (revise once, with the verifier's problems)
                                 ├─► action       (draft a change ticket, if asked and allowed)
                                 └─► finish

Every node's result is saved by the checkpointer (SQLite locally, PostgreSQL in Docker) before the next
node starts (durability "sync"), so a run killed at any point resumes from its last finished node with
the same thread ID, and finished steps (and their tool and model calls) are not repeated.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy

from eai.agents.checks import cite_contradictions, describe, find_contradictions
from eai.agents.context import AgentContext, emit
from eai.agents.prompts import load_prompts
from eai.agents.specialists import work_step
from eai.agents.state import SPECIALISTS, AgentState
from eai.agents.supervisor import draft_ticket, make_plan, make_replan, verify, write_answer
from eai.agents.toolbox import ToolBox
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


def build_answer(state: dict) -> dict:
    verdict = state.get("verdict", {})
    return {"text": state.get("draft", ""), "verified": bool(verdict.get("passed")), "problems": verdict.get("problems", []),
            "checked_by": verdict.get("checked_by", []), "citations": verdict.get("citations", {}),
            "evidence": cited_evidence(state), "evidence_found": len(state.get("evidence", {})),
            "contradictions": state.get("contradictions", []), "replans": state.get("replans", 0),
            "plan": state.get("plan", []), "plan_source": state.get("plan_source"),
            "tool_calls": len(state.get("tool_events", [])), "ticket": state.get("ticket"),
            "llm": cost_summary(state.get("llm_calls", []))}


def build_graph(ctx: AgentContext, checkpointer=None):
    async def plan_node(state: AgentState) -> dict:
        plan, how, calls = await make_plan(ctx, state["question"], state.get("systems"), state.get("allow_actions", False))
        steps = [{"id": f"p{i}", "agent": s.agent, "goal": s.goal, "status": "pending"} for i, s in enumerate(plan.steps, 1)]
        emit("plan", steps=steps, source=how, draft_ticket=plan.draft_ticket, rationale=plan.rationale)
        return {"plan": steps, "plan_source": how, "draft_ticket": plan.draft_ticket, "replans": 0, "revisions": 0,
                "llm_calls": calls, "trace": [{"node": "plan", "how": how,
                                               "steps": [f"{s['id']} {s['agent']}: {s['goal']}" for s in steps]}]}

    def specialist(role: str):
        async def node(state: AgentState) -> dict:
            step = current_step(state)
            emit("step", step=step["id"], agent=role, goal=step["goal"])
            prior = "\n".join(f"- {f['agent']}: {f['text'][:600]}" for f in state.get("findings", []))
            run, text, how = await work_step(ctx, role, step["id"], state["question"], step["goal"], prior,
                                             state.get("systems"), state.get("evidence", {}))
            handles = {e["handle"] for e in run.evidence.items.values()}
            cites = [h for h in handles_in(text) if h in handles]
            finding = {"step": step["id"], "agent": role, "goal": step["goal"], "text": text, "cites": cites,
                       "facts": run.facts(), "how": how}
            emit("finding", step=step["id"], agent=role, text=text, cites=cites, how=how)
            plan = [dict(s, status="done") if s["id"] == step["id"] else s for s in state["plan"]]
            return {"findings": [finding], "evidence": run.evidence.new, "tool_events": run.events,
                    "llm_calls": run.calls, "plan": plan,
                    "trace": [{"node": role, "step": step["id"], "how": how,
                               "tools": [f"{e['tool']}: {e['summary']}" for e in run.events]}]}
        return node

    async def check_node(state: AgentState) -> dict:
        finding = state["findings"][-1]
        new = find_contradictions(ctx, state, finding)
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
        emit("draft", how=how, revision=state.get("revisions", 0))
        return {"draft": text, "llm_calls": calls,
                "trace": [{"node": "synthesize", "how": how, "revision": state.get("revisions", 0)}]}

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
        return update

    def after_verify(state: AgentState) -> str:
        verdict = state.get("verdict", {})
        if verdict.get("revise"):
            return "synthesize"
        if verdict.get("passed") and state.get("draft_ticket") and state.get("allow_actions"):
            return "action"
        return "finish"

    async def action_node(state: AgentState) -> dict:
        ticket, events, calls = await draft_ticket(ctx, state)
        emit("ticket", **ticket)
        return {"ticket": ticket, "tool_events": events, "llm_calls": calls,
                "trace": [{"node": "action", "ticket": ticket.get("id") or ticket.get("error")}]}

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
    g.add_node("action", action_node)
    g.add_node("finish", finish_node)

    routes = {**{r: r for r in SPECIALISTS}, "synthesize": "synthesize"}
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", next_step, routes)
    for role in SPECIALISTS:
        g.add_edge(role, "check")
    g.add_conditional_edges("check", after_check, {**routes, "replan": "replan"})
    g.add_conditional_edges("replan", next_step, routes)
    g.add_edge("synthesize", "verify")
    g.add_conditional_edges("verify", after_verify, {"synthesize": "synthesize", "action": "action", "finish": "finish"})
    g.add_edge("action", "finish")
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
    async def open(cls, settings, runtime, llm="runtime", checkpoints: str | None = None):
        from eai.mcp import build_servers

        toolbox = await ToolBox(build_servers(settings, runtime)).load()
        ctx = AgentContext(settings=settings, toolbox=toolbox,
                           llm=runtime.answers.llm if llm == "runtime" else llm,
                           prompts=load_prompts(settings.agents.prompts), graph=runtime.graph,
                           lookup=runtime.store.by_id.get)
        ctx.load_sandbox_catalog()
        async with open_checkpointer(checkpoints or settings.agents.checkpoints) as saver:
            yield cls(ctx, build_graph(ctx, saver))

    @staticmethod
    def config(thread_id: str) -> dict:
        return {"configurable": {"thread_id": thread_id}, "recursion_limit": RECURSION_LIMIT}

    async def stream(self, question: str | None = None, systems: list[str] | None = None, allow_actions: bool = False,
                     thread_id: str | None = None, resume: bool = False) -> AsyncIterator[dict]:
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
            inputs = None
        else:
            if snapshot.values:
                raise ThreadError(f"Thread ID '{thread_id}' is already used; resume it or start a new one.")
            try:
                self.ctx.settings.sources_for(systems)
            except KeyError as exc:
                raise ThreadError(str(exc.args[0])) from exc
            inputs = {"question": question, "systems": systems or None, "allow_actions": bool(allow_actions),
                      "thread_id": thread_id}
        yield {"event": "start", "thread_id": thread_id, "resumed": resume,
               "next": list(snapshot.next) if resume else ["plan"]}
        async for mode, data in self.graph.astream(inputs, config, stream_mode=["custom", "updates"], durability="sync"):
            if mode == "custom":
                yield data
            else:
                for node in data:
                    yield {"event": "node_done", "node": node}
        final = await self.graph.aget_state(config)
        yield {"event": "done", "thread_id": thread_id, "resumed": resume, "answer": final.values.get("answer")}

    async def run(self, question: str, systems=None, allow_actions: bool = False, thread_id: str | None = None) -> dict:
        events = [e async for e in self.stream(question, systems, allow_actions, thread_id)]
        return await self.values(events[-1]["thread_id"])

    async def resume(self, thread_id: str) -> dict:
        [e async for e in self.stream(thread_id=thread_id, resume=True)]
        return await self.values(thread_id)

    async def values(self, thread_id: str) -> dict:
        snap = await self.graph.aget_state(self.config(thread_id))
        return {**snap.values, "next": list(snap.next)}


def mermaid(graph) -> str:
    return graph.get_graph().draw_mermaid()
