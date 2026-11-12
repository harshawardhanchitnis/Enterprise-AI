"""The supervisor (plan, replan, final answer), the verifier and the action agent.

Model replies that must be structured (plans, verdicts, tickets) are JSON validated with Pydantic; a
reply that does not validate is never used, and the rule-based version is used instead and recorded
as such. A free-only violation (FreeModelError) is never caught here: it stops the whole run.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from eai.agents.checks import describe, rules_replan
from eai.agents.context import AgentContext, unavailable
from eai.agents.state import Plan, ReplanSteps, parse_model
from eai.answer.citations import HANDLE, check_citations
from eai.llm.client import LLMUnavailable
from eai.models import Passage

TICKET_WORDS = re.compile(r"\b(ticket|change request|raise a change|draft a change|open a change|file a change)\b", re.I)
IMPACT_WORDS = re.compile(r"\b(impact|break|breaks|rename|renaming|drop|dropping|change|changing|affect|affects|"
                          r"downstream|depend|depends|depending|lineage|upstream|uses|used by|reads?|read by|"
                          r"writes?|written by|loads?|feeds?)\b", re.I)
DATA_WORDS = re.compile(r"\b(how many|count|rows?|values?|sample|data|records?|average|total|sum|per month|"
                        r"distinct|most|least|number of)\b", re.I)
# Replies that must be JSON (plans, replans, verdicts, tickets): free reasoning models think before they
# answer, and that hidden reasoning counts against max_tokens, so these calls get more room (free; only slower).
STRUCTURED_TOKENS = 4096


def _unusable(record: dict, why: str) -> str:
    return "cut off by the token limit" if record.get("truncated") else why


CODE_WORDS = re.compile(r"\b(class|method|java|endpoint|api|controller|repository|code|implemented|implementation|"
                        r"validat\w*|service|function)\b", re.I)


# ------------------------------------------------------------------------------------------------ plan

def rules_plan(question: str, allow_actions: bool) -> Plan:
    steps = []
    if IMPACT_WORDS.search(question):
        steps.append({"agent": "impact_analyst", "goal": f"Walk the dependency graph for the objects in: {question}"})
    if DATA_WORDS.search(question):
        steps.append({"agent": "data_analyst", "goal": f"Get the facts from the sample database for: {question}"})
    if CODE_WORDS.search(question) or not steps:
        steps.append({"agent": "code_analyst", "goal": f"Find the code, API and documents that answer: {question}"})
    return Plan.model_validate({"steps": steps[:3], "draft_ticket": bool(allow_actions and TICKET_WORDS.search(question)),
                                "rationale": "rule-based plan from the question's wording"})


async def make_plan(ctx: AgentContext, question: str, systems, allow_actions: bool) -> tuple[Plan, str, list[dict]]:
    if ctx.llm is None:
        return rules_plan(question, allow_actions), "rules (no model configured)", []
    messages = [{"role": "system", "content": ctx.prompt("supervisor")},
                {"role": "user", "content": f"Question: {question}\nSystems chosen by the user: "
                 f"{', '.join(systems) if systems else 'none (all)'}\nMay draft a change ticket: {allow_actions}"}]
    try:
        turn, record = await ctx.ask("plan", messages, max_tokens=STRUCTURED_TOKENS)
    except LLMUnavailable as exc:
        return rules_plan(question, allow_actions), f"rules (no free model could answer: {unavailable(exc)})", []
    plan, why = parse_model(Plan, turn.content)
    if plan is None:
        return rules_plan(question, allow_actions), f"rules (the model's plan was not usable: {_unusable(record, why)})", [record]
    plan.draft_ticket = bool(plan.draft_ticket and allow_actions)
    return plan, "model", [record]


async def make_replan(ctx: AgentContext, state: dict, new: list[dict]) -> tuple[list[dict], list[dict], str, list[dict]]:
    """Steps to add, steps to drop, how the replan was made, model calls."""
    plan = state["plan"]
    rule_steps, rule_drop = [], []
    for c in new:
        add, drop = rules_replan(c, plan)
        rule_steps += add
        rule_drop += [d for d in drop if d not in rule_drop]
    if ctx.llm is None:
        return rule_steps[:2], rule_drop, "rules (no model configured)", []
    done = "\n".join(f"- {f['agent']} ({f['goal']}): {f['text'][:400]}" for f in state.get("findings", []))
    remaining = "\n".join(f"- {s['agent']}: {s['goal']}" for s in plan if s["status"] == "pending") or "- none"
    messages = [{"role": "system", "content": ctx.prompt("supervisor")},
                {"role": "user", "content": f"Replan. Question: {state['question']}\nDone so far:\n{done}\n"
                 f"Remaining steps:\n{remaining}\nThe tools disagree:\n" + "\n".join(f"- {describe(c)}" for c in new)
                 + '\nReturn only the new steps that resolve this, as {"steps": [...], "rationale": "..."}.'}]
    try:
        turn, record = await ctx.ask("replan", messages, max_tokens=STRUCTURED_TOKENS)
    except LLMUnavailable as exc:
        return rule_steps[:2], rule_drop, f"rules (no free model could answer: {unavailable(exc)})", []
    steps, why = parse_model(ReplanSteps, turn.content)
    if steps is None:
        return rule_steps[:2], rule_drop, f"rules (the model's replan was not usable: {_unusable(record, why)})", [record]
    return [s.model_dump() for s in steps.steps], rule_drop, "model", [record]


# ------------------------------------------------------------------------------------------------ answer

def handles_of(evidence: dict[str, dict]) -> dict[str, Passage]:
    return {e["handle"]: Passage(id=e["id"], source=e.get("source") or "", path=e.get("path") or "",
                                 layer=e.get("layer") if e.get("layer") in ("code", "api", "data", "etl", "bi", "doc", "ai") else "data",
                                 language="", kind=e.get("kind") or "", symbol=e.get("symbol") or "",
                                 start_line=int(e.get("start_line") or 0), end_line=int(e.get("end_line") or 0),
                                 text=e.get("text") or "")
            for e in evidence.values()}


def _evidence_list(state: dict, limit_chars: int = 14000) -> str:
    cited = {h for f in state.get("findings", []) for h in f.get("cites", [])}
    entries = sorted(state.get("evidence", {}).values(), key=lambda e: (e["handle"] not in cited, int(e["handle"][1:])))
    out, used = [], 0
    for e in entries:
        line = (f"[{e['handle']}] {e.get('kind')} `{e.get('symbol')}` ({e.get('layer')}, {e.get('path')} "
                f"lines {e.get('start_line')}-{e.get('end_line')}): {' '.join((e.get('text') or '').split())[:500]}")
        if used + len(line) > limit_chars:
            break
        out.append(line)
        used += len(line)
    return "\n".join(out)


def rules_answer(state: dict) -> str:
    parts = []
    for f in state.get("findings", []):
        parts.append(f"**{f['agent'].replace('_', ' ').title()}**\n{f['text']}")
    for c in state.get("contradictions", []):
        parts.append(f"{describe(c)}.")
    handles = sorted({m.group(0) for p in parts for m in HANDLE.finditer(p)}, key=lambda h: int(h[2:-1]))
    return "\n\n".join(parts) + ("\n\nSources: " + "".join(handles) if handles else "")


async def write_answer(ctx: AgentContext, state: dict) -> tuple[str, str, list[dict]]:
    if ctx.llm is None:
        return rules_answer(state), "rules (no model configured)", []
    findings = "\n\n".join(f"{f['agent']} (goal: {f['goal']}):\n{f['text']}" for f in state.get("findings", []))
    disagreements = "\n".join(f"- {describe(c)}" for c in state.get("contradictions", [])) or "- none"
    problems = state.get("verdict", {}).get("problems") if state.get("revisions") else None
    messages = [{"role": "system", "content": ctx.prompt("writer")},
                {"role": "user", "content": f"Question: {state['question']}\n\nFindings:\n{findings}\n\n"
                 f"Evidence:\n{_evidence_list(state)}\n\nWhere the tools disagreed:\n{disagreements}"
                 + ("\n\nA reviewer found these problems in your previous draft; fix every one:\n"
                    + "\n".join(f"- {p}" for p in problems) if problems else "")
                 + "\n\nAnswer only from the findings and evidence, with a handle after every claim."}]
    try:
        turn, record = await ctx.ask("answer", messages)
    except LLMUnavailable as exc:
        return rules_answer(state), f"rules (no free model could answer: {unavailable(exc)})", []
    text = turn.content.strip()
    if not text:
        return rules_answer(state), "rules (the model returned no answer)", [record]
    return text, "model", [record]


# ------------------------------------------------------------------------------------------------ verify

class Verdict(BaseModel):
    supported: bool
    problems: list[str] = Field(default_factory=list, max_length=20)


MIN_COVERAGE = 0.6
# Evidence made by the tools during a run (query results, graph walks), not passages in the index:
# citable in answers, but a ticket must point at indexed sources.
TOOL_FACTS = ("sandbox:", "graph:")


PASSAGE_CHARS = 2500
EVIDENCE_CHARS = 16000


def cited_evidence(ctx: AgentContext, handles: dict[str, Passage], cited: list[dict]) -> str:
    """What the verifier reads for each cited handle: the full indexed passage (the register keeps only an
    excerpt, which once made a supported claim look unsupported), or the tool's fact as recorded."""
    out, used = [], 0
    for c in cited:
        p = None if c["passage_id"].startswith(TOOL_FACTS) else ctx.lookup(c["passage_id"])
        text = " ".join((p.text if p else handles[c["handle"]].text).split())[:PASSAGE_CHARS]
        if used + len(text) > EVIDENCE_CHARS:
            text = text[:max(0, EVIDENCE_CHARS - used)] + " ... (cut)"
        out.append(f"[{c['handle']}] {text}")
        used += len(text)
        if used >= EVIDENCE_CHARS:
            break
    return "\n".join(out)


async def verify(ctx: AgentContext, state: dict) -> tuple[dict, list[dict]]:
    """Code checks first (every handle exists, most claims cited, disagreements reported), then the model
    judges whether the cited evidence supports each claim."""
    draft = state.get("draft", "")
    handles = handles_of(state.get("evidence", {}))
    cit = check_citations(draft, handles)
    problems = []
    if cit["unknown"]:
        problems.append(f"These handles do not exist: {', '.join(cit['unknown'])}. Use only listed handles.")
    if handles and not cit["cited"]:
        problems.append("The answer cites no evidence at all.")
    elif cit["claims"] and cit["coverage"] < MIN_COVERAGE:
        problems.append(f"Only {cit['cited_claims']} of {cit['claims']} claims carry a handle; cite every claim.")
    for c in state.get("contradictions", []):
        if c["subject"].split(".")[-1].lower() not in draft.lower():
            problems.append(f"The answer does not mention that the tools disagree about `{c['subject']}` ({c['kind']}).")
    checked_by, calls = ["code"], []
    if ctx.llm is not None and cit["cited"] and not cit["unknown"]:
        cited = cited_evidence(ctx, handles, cit["cited"])
        established = "\n".join(f"- {describe(c)}" for c in state.get("contradictions", []))
        messages = [{"role": "system", "content": ctx.prompt("verifier")},
                    {"role": "user", "content": f"Draft:\n{draft}\n\nEvidence it cites:\n{cited}"
                     + (f"\n\nEstablished by code checks during the run (true, with the handles of both sides):\n"
                        f"{established}" if established else "")}]
        try:
            turn, record = await ctx.ask("verify", messages, max_tokens=STRUCTURED_TOKENS)
            calls.append(record)
            verdict, why = parse_model(Verdict, turn.content)
            if verdict is None:
                checked_by.append(f"model (reply not usable: {_unusable(record, why)}; code checks only)")
            else:
                checked_by.append("model")
                problems += [p for p in verdict.problems if p.strip()][:8]
                if not verdict.supported and not verdict.problems:
                    problems.append("The verifier found claims the cited evidence does not support.")
        except LLMUnavailable as exc:
            checked_by.append(f"model unavailable ({unavailable(exc)}); code checks only")
    return {"passed": not problems, "problems": problems, "citations": cit, "checked_by": checked_by}, calls


# ------------------------------------------------------------------------------------------------ action

class TicketText(BaseModel):
    title: str = Field(min_length=5, max_length=120)
    summary: str = Field(min_length=20, max_length=4000)
    priority: str = Field(pattern="^(low|medium|high)$")


async def draft_ticket(ctx: AgentContext, state: dict) -> tuple[dict, list[dict], list[dict]]:
    """The Action agent: a draft ticket from the verified answer, through the change-desk server only."""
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
    args = {"title": text.title, "summary": text.summary, "priority": text.priority, "affected": affected[:50],
            "evidence": evidence[:50], "idempotency_key": f"{state.get('thread_id', 'run')}:ticket"}
    outcome = await ctx.toolbox.call("action", "draft_ticket", args)
    event = {"step": "action", "agent": "action", "tool": "draft_ticket", "args": {k: v for k, v in args.items()
             if k != "summary"}, "ok": outcome.ok, "summary": outcome.summary(), "cites": [], "ms": outcome.ms}
    ticket = outcome.data if outcome.ok else {"error": outcome.error}
    return ticket, [event], calls

