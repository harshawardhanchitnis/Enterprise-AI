"""C1 baseline: one ReAct agent with every read-only tool, no supervisor, no checks, no verifier loop.

Same tools, same free model chain and the same citation check as the team (C2), so the two can be
compared on the same questions: what do planning, specialisation, cross-checks and verification add?
"""

from __future__ import annotations

import time
import uuid

from eai.agents.context import AgentContext, unavailable
from eai.agents.graph import cost_summary
from eai.agents.specialists import StepRun, react, rules_code, rules_impact
from eai.agents.supervisor import MIN_COVERAGE, handles_of
from eai.answer.citations import HANDLE, check_citations
from eai.llm.client import LLMUnavailable


async def run_single_agent(ctx: AgentContext, question: str, systems: list[str] | None = None,
                           role: str = "single_agent") -> dict:
    """role "single_agent_text" (experiment E4) leaves it only the text tools: search and get_passage."""
    t0 = time.perf_counter()
    run = StepRun(ctx, role, "c1", {}, f"c1-{uuid.uuid4().hex[:10]}")
    text, how = "", "rules (no model configured)"
    if ctx.llm is not None:
        try:
            text, how = await react(run, question, "Answer the question.", "", systems), "model"
        except LLMUnavailable as exc:
            how = f"rules (no free model could answer: {unavailable(exc)})"
    if not run.outcomes and how != "model" and role == "single_agent":
        await rules_impact(run, question, question, systems)
        await rules_code(run, question, question, systems)
    if not text:
        text = run.summary_text()
        found = sorted({m.group(0) for m in HANDLE.finditer(text)}, key=lambda h: int(h[2:-1]))
        text += ("\nSources: " + "".join(found)) if found else ""
    cit = check_citations(text, handles_of(run.evidence.items))
    by_handle = {e["handle"]: e for e in run.evidence.items.values()}
    evidence = [{"handle": c["handle"], "path": by_handle[c["handle"]].get("path"),
                 "text": by_handle[c["handle"]].get("text")} for c in cit["cited"]]
    return {"config": "C1", "evidence": evidence, "question": question, "text": text, "how": how, "citations": cit,
            "verified": bool(cit["valid"] and cit["cited"] and cit["coverage"] >= MIN_COVERAGE),
            "tool_calls": len(run.events), "tools": [f"{e['tool']}: {e['summary']}" for e in run.events],
            "llm": cost_summary(run.calls), "seconds": round(time.perf_counter() - t0, 1)}
