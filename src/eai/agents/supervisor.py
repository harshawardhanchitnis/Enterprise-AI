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
from eai.answer.citations import HANDLE, check_citations, handles_in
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
    return "cut off before it was finished" if record.get("truncated") else why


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


async def make_plan(ctx: AgentContext, question: str, systems, allow_actions: bool,
                    background: str = "", seed: str = "") -> tuple[Plan, str, list[dict]]:
    if ctx.llm is None:
        return rules_plan(question, allow_actions), "rules (no model configured)", []
    if getattr(ctx.cfg, "plan_simple_by_rules", False) and systems and len(systems) == 1 and not allow_actions:
        plan = rules_plan(question, allow_actions)
        if len(plan.steps) == 1:  # one system, no ticket, one obvious specialist: no model needed to plan it
            return plan, "rules (a simple question: the planning call was skipped)", []
    messages = [{"role": "system", "content": ctx.prompt("supervisor")},
                {"role": "user", "content": (f"Background from memory (not evidence):\n{background}\n\n" if background else "")
                 + f"Question: {question}\nSystems chosen by the user: "
                 f"{', '.join(systems) if systems else 'none (all)'}\nMay draft a change ticket: {allow_actions}"
                 + (f"\n\nA search for the question found these passages (where the answer probably lives):\n{seed}"
                    if seed else "")}]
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
        from eai.source_evidence import excerpt

        text = excerpt(e.get('text') or '', state.get('question', ''), 1400)
        line = (f"[{e['handle']}] {e.get('kind')} `{e.get('symbol')}` ({e.get('layer')}, {e.get('path')} "
                f"lines {e.get('start_line')}-{e.get('end_line')}): {text}")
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
                {"role": "user", "content": (f"Background from memory (not evidence; never cite it):\n"
                                             f"{state['background']}\n\n" if state.get("background") else "")
                 + f"Question: {state['question']}\n\nFindings:\n{findings}\n\n"
                 f"Evidence:\n{_evidence_list(state)}\n\nWhere the tools disagreed:\n{disagreements}"
                 + ("\n\nA reviewer found these problems in your previous draft; fix every one:\n"
                    + "\n".join(f"- {p}" for p in problems) if problems else "")
                 + "\n\nAnswer only from the findings and evidence, with a handle after every claim."}]
    try:
        turn, record = await ctx.ask("answer", messages)
        records = [record]
        if TOOL_MARKUP.search(turn.content or ""):
            # The writer has no tools, but a model sometimes answers with a tool call written as text
            # ("<tool_call><function=get_passage>..."): ask once more, saying so, before it counts as a draft.
            messages += [{"role": "assistant", "content": turn.content},
                         {"role": "user", "content": "You have no tools in this step and none will run. Write the "
                                                     "answer now from the findings and evidence above, with a handle "
                                                     "after every claim."}]
            turn, record = await ctx.ask("answer", messages)
            records.append(record)
    except LLMUnavailable as exc:
        return rules_answer(state), f"rules (no free model could answer: {unavailable(exc)})", []
    text = TOOL_MARKUP.sub("", turn.content or "").strip()
    if not text:
        return rules_answer(state), "rules (the model returned no answer)", records
    return source_definitions(ctx, state, text), "model", records


# A tool call written into a text answer: <tool_call>...</tool_call> or <function=...>...</function>.
TOOL_MARKUP = re.compile(r"<tool_call>.*?(?:</tool_call>|\Z)|<function=[^>]*>.*?(?:</function>|\Z)", re.S)


def source_definitions(ctx: AgentContext, state: dict, text: str) -> str:
    """Keep source attribution and actual requested formulas separate from generated paraphrases.

    Only evidence already obtained through tools can supply a definition. This is not an answer cache
    or a list of expected facts; the formulas and symbols come from the current indexed source.
    """
    from eai.source_evidence import excerpt, named_assets, terms

    evidence = state.get('evidence', {})
    cited = set(handles_in(text))
    for entry in evidence.values():
        if entry.get('handle') in cited and entry.get('kind') == 'method':
            symbol = '.'.join(entry.get('symbol', '').split('.')[-2:])
            if symbol and symbol.casefold() not in text.casefold():
                text += f"\n\nSource function: `{symbol}` [{entry['handle']}]."
            break
    if not ctx.use_knowledge_graph:
        return text
    sources = set(ctx.settings.sources_for(state['systems'])) if state.get('systems') else None
    for nid in named_assets(ctx.graph, state.get('question', ''), sources):
        node = ctx.graph.graph.nodes[nid]
        pid = node.get('passage_id')
        if node.get('kind') != 'measure' or pid not in evidence:
            continue
        passage = ctx.lookup(pid)
        if passage is None or 'DAX:\n' not in passage.text:
            continue
        formula = passage.text.split('DAX:\n', 1)[1].strip()
        if not formula or len(formula) > 2000:
            continue
        if re.sub(r'\s+', '', formula).casefold() not in re.sub(r'\s+', '', text).casefold():
            name = (node.get('props') or {}).get('measure') or node.get('name', '').rsplit('.', 1)[-1].strip('[]')
            text += f"\n\nSource DAX for `{name}` [{evidence[pid]['handle']}]:\n```dax\n{formula}\n```"
        if re.search(r'\bsource\s+file\b|\blineage\b|\bwhat\s+feeds\b|\bwhere\b.{0,70}\bcome\b',
                     state.get('question', ''), re.I):
            fields = [n for n in ctx.graph.dependencies(nid, 12)
                      if n.get('layer') == 'data' and n.get('kind') == 'column'
                      and n.get('passage_id') in evidence]
            if fields:
                text += (f"\n\nStatic source-field mappings for this measure [{evidence[pid]['handle']}]. "
                         "Possible links require runtime confirmation.\n\n"
                         "| Source field | Confidence | Evidence |\n|---|---|---|\n")
                for field in fields[:10]:
                    label = field['name'].replace('|', r'\|')
                    handle = evidence[field['passage_id']]['handle']
                    text += f"| `{label}` | {field.get('confidence', 'possible')} | [{handle}] |\n"
                if len(fields) > 10:
                    text += f"\n{len(fields) - 10} further field mappings are omitted; inspect the full lineage.\n"
    question = state.get('question', '')
    query_question = bool(re.search(r'\bquery\b', question, re.I))
    cleaning_question = bool(re.search(r'\b(cleaned|cleaning|normaliz\w*|transform\w*)\b', question, re.I))
    if query_question or cleaning_question:
        snippets = []
        # Retrieve only already-registered source evidence, never a case/reference answer.
        for pid, entry in evidence.items():
            p = ctx.lookup(pid)
            if not p:
                continue
            if query_question and p.kind == 'method' and re.search(r'\bSELECT\b|createQuery|CriteriaBuilder', p.text, re.I):
                snippets.append(('Query implementation', p, entry))
            elif cleaning_question and p.kind == 'procedure' and re.search(r'\bCASE\b|\bREPLACE\s*\(', p.text, re.I):
                snippets.append(('Transformation definition', p, entry))
        words = terms(question)
        fields = [n.get('name', '').split('.')[-1] for _, n in ctx.graph.graph.nodes(data=True)
                  if n.get('kind') == 'field' and n.get('passage_id') in evidence
                  and words & terms(n.get('name', '').split('.')[-1])]
        snippets.sort(key=lambda s: (-sum(20 if f.lower().endswith(('id', 'key')) else 5 for f in fields
                                         if re.search(r'\b' + re.escape(f) + r'\b', s[1].text, re.I)),
                                     -sum(s[1].text.lower().count(w) for w in words)))
        for title, p, entry in snippets[:1]:
            # The focused registered window includes lineage field aliases (e.g. an abbreviated
            # database column) that may not occur in the user's everyday wording.
            focus = question + ' ' + entry.get('text', '')
            window = excerpt(p.text, focus, 1500)
            language = 'java' if p.kind == 'method' else 'sql'
            text += f"\n\n{title}: `{p.symbol}` [{entry['handle']}]:\n```{language}\n{window}\n```"
    return text + walk_listing(ctx, state, text)


WALK_LISTED = 40
# A change question in its inflected forms ("were renamed", "is removed", "would stop working").
CHANGE_WORDS = re.compile(r"\b(renam\w*|drop\w*|delet\w*|remov\w*|chang\w*|break\w*|broke\w*|affect\w*|impact\w*)\b|"
                          r"\bstop(?:s|ped)? working\b", re.I)


def walk_listing(ctx: AgentContext, state: dict, text: str) -> str:
    """For a change question, everything the dependency walk from the changed object reached, by layer and
    with its confidence: the written answer keeps to a few bullets, and an omitted dependant is a wrong answer."""
    question = state.get("question", "")
    if not (IMPACT_WORDS.search(question) or CHANGE_WORDS.search(question)):
        return ""
    walks = [e for e in state.get("evidence", {}).values() if e.get("kind") == "impact_walk" and e.get("walk_items")]
    out = ""
    for walk in walks[:2]:
        node = ctx.graph.graph.nodes.get(walk.get("symbol"), {}) if ctx.graph is not None else {}
        label = node.get("name") or walk.get("symbol", "")
        by_layer: dict[str, list[str]] = {}
        for item in walk["walk_items"][:WALK_LISTED]:
            by_layer.setdefault(item.get("layer") or "other", []).append(
                f"`{item['name']}` ({item.get('kind')}, {item.get('confidence')})")
        total = walk.get("walk_total") or len(walk["walk_items"])
        more = f", the first {WALK_LISTED} listed" if total > WALK_LISTED else ""
        out += (f"\n\nEverything the dependency walk from `{label}` reaches ({total} objects{more}) "
                f"[{walk['handle']}]:\n" + "\n".join(f"- {layer}: " + "; ".join(names) + f" [{walk['handle']}]"
                                                    for layer, names in by_layer.items()))
    return out


# ------------------------------------------------------------------------------------------------ verify

class Verdict(BaseModel):
    supported: bool
    problems: list[str] = Field(default_factory=list, max_length=20)


MIN_COVERAGE = 0.6
# Evidence made by the tools during a run (query results, graph walks), not passages in the index:
# citable in answers, but a ticket must point at indexed sources.
TOOL_FACTS = ("sandbox:", "graph:")


PASSAGE_CHARS = 2500
TOOL_FACT_CHARS = 4000  # a dependency walk lists up to 60 objects
EVIDENCE_CHARS = 16000


def cited_evidence(ctx: AgentContext, handles: dict[str, Passage], cited: list[dict], question: str = "") -> str:
    """What the verifier reads for each cited handle: the full indexed passage (the register keeps only an
    excerpt, which once made a supported claim look unsupported), or the tool's fact as recorded."""
    out, used = [], 0
    for c in cited:
        p = None if c["passage_id"].startswith(TOOL_FACTS) else ctx.lookup(c["passage_id"])
        from eai.source_evidence import excerpt

        registered = handles[c["handle"]].text
        text = excerpt(p.text, question + " " + registered, PASSAGE_CHARS) if p else registered[:TOOL_FACT_CHARS]
        if used + len(text) > EVIDENCE_CHARS:
            text = text[:max(0, EVIDENCE_CHARS - used)] + " ... (cut)"
        source = p or handles[c['handle']]
        out.append(f"[{c['handle']}] {source.kind} {source.symbol} ({source.path}): {text}")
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
    from eai.answer import checks
    from eai.answer.claims import strip_quotes

    systems = state.get("systems")
    # what the writer saw: each excerpt with its path and symbol (generated passages have no graph node), and
    # the rows of each query result (values such as a customer's name are names too)
    excerpts = {e["handle"]: f"{e.get('path') or ''} lines {e.get('start_line') or ''}-{e.get('end_line') or ''}\n"
                             + "\n".join(str(e.get(k) or "") for k in ("symbol", "text", "query_rows"))
                for e in state.get("evidence", {}).values()}
    settings = getattr(ctx, "settings", None)
    lineage_of = getattr(ctx, "lineage_of", None)
    found = checks.run(getattr(settings, "checks", None), draft, state.get("question", ""), excerpts,
                       getattr(ctx, "graph", None), set(settings.sources_for(systems)) if systems and settings else None,
                       list(settings.systems()) if settings else [], lineage_of() if lineage_of else None, slow=True)
    cit["checks"], cit["unknown_names"] = found, found["unknown_names"]
    problems += found["problems"]
    draft = strip_quotes(draft)  # the model verifier reads what the reader will see
    if handles and not cit["cited"]:
        problems.append("The answer cites no evidence at all.")
    elif cit["claims"] and cit["coverage"] < MIN_COVERAGE:
        problems.append(f"Only {cit['cited_claims']} of {cit['claims']} claims carry a handle; cite every claim.")
    for c in state.get("contradictions", []):
        if c["subject"].split(".")[-1].lower() not in draft.lower():
            problems.append(f"The answer does not mention that the tools disagree about `{c['subject']}` ({c['kind']}).")
    cited_handles = {c['handle'] for c in cit['cited']}
    query_evidence = {e['handle']: e for e in state.get('evidence', {}).values()
                      if e.get('handle') in cited_handles and e.get('kind') == 'query_result' and 'query_rows' in e}
    if query_evidence:
        from eai.data_answers import untraced_numbers

        extra = []
        # Graph counts and source line numbers have their own evidence. Check the claims
        # citing query results, not unrelated numeric facts in another analyst's paragraph.
        for claim in re.split(r'(?<=[.!?])\s+|\n+', draft):
            used = [e for h, e in query_evidence.items() if f'[{h}]' in claim]
            if used:
                plain = re.sub(r'`[^`]*`', '', claim)
                extra.extend(untraced_numbers(plain, state.get('question', ''), [r for e in used for r in e['query_rows']]))
        if extra:
            problems.append('These final-answer numbers are not in the cited query results: '
                            + ', '.join(f'{n:g}' for n in sorted(set(extra))) + '. Compute them in SQL or remove them.')
    checked_by, calls = ["code"], []
    skip_model = (getattr(ctx.cfg, "model_verify", "always") == "when_needed" and not problems
                  and cit["claims"] and cit["coverage"] >= 1.0 and not state.get("contradictions"))
    if skip_model:
        checked_by.append("model skipped (every code check passed; agents.model_verify: when_needed)")
    elif ctx.llm is not None and cit["cited"] and not cit["unknown"]:
        cited = cited_evidence(ctx, handles, cit["cited"], state.get('question', ''))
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
    # advisory code findings (links the graph does not confirm, the fact-check model's contradictions) are shown
    # with the answer but do not fail it
    return {"passed": not problems, "problems": problems, "notes": found["notes"], "citations": cit,
            "checked_by": checked_by}, calls
