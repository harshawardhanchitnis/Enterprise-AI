"""The specialists: Code Analyst, Data & BI Analyst and Impact Analyst.

Each works one plan step with a ReAct loop (the model reasons, calls a tool, reads the result, repeats)
over the MCP tools its role may use, at most ``agents.max_tool_calls`` calls. Without a model, or if
every free model is unavailable, each follows a fixed rule-based recipe with the same tools, so the
workflow still runs end to end (and the tests need no model at all).
"""

from __future__ import annotations

import json
import re

import sqlglot
from sqlglot import exp

from eai.agents.context import AgentContext, emit, object_names, unavailable
from eai.agents.toolbox import Evidence, ToolOutcome
from eai.llm.client import LLMUnavailable

COUNT_WORDS = re.compile(r"\b(how many|count|number of)\b", re.I)
# "what does X depend on", "where does X come from": walk upstream; otherwise downstream (what X affects)
UPSTREAM = re.compile(r"\b(does \S+(?: \S+)? depend on|depends? on what|come from|comes from|built from|"
                      r"sources? of|upstream)\b", re.I)
TRACE_REQUEST = re.compile(r"\b(trace|lineage|call.chain|request.flow|upstream|feeds?|calculated|cleaned)\b|"
                           r"which.{0,100}\bmethods?\b|where.{0,100}\b(come|source|built)\b|"
                           r"\b(table and column|source file)\b", re.I)

ROLE_PROMPT = {"code_analyst": "code_analyst", "data_analyst": "data_analyst", "impact_analyst": "impact_analyst",
               "single_agent": "single_agent", "single_agent_text": "single_agent"}


class StepRun:
    """One specialist step: its evidence, tool events and model calls."""

    def __init__(self, ctx: AgentContext, role: str, step_id: str, evidence: dict, thread_id: str | None = None):
        self.ctx, self.role, self.step_id, self.thread_id = ctx, role, step_id, thread_id
        self.evidence = Evidence(evidence, ctx.lookup)
        self.outcomes: list[ToolOutcome] = []
        self.events: list[dict] = []
        self.calls: list[dict] = []
        self.question = ""

    def resolve_handle(self, name: str, args: dict) -> dict:
        """Models often pass a handle they were shown ("S3") where a tool wants a passage or node ID."""
        ref = str(args.get("id", "")).strip("[] ") if isinstance(args, dict) else ""
        if not re.fullmatch(r"S\d+", ref):
            return args
        entry = next((e for e in self.evidence.items.values() if e["handle"] == ref), None)
        if entry is None:
            return args
        if name == "get_passage":
            return {**args, "id": entry["id"]}
        if name in ("inspect_asset", "get_node", "dependencies", "impact", "trace_lineage"):
            passage = self.ctx.lookup(entry["id"])
            if passage is not None and passage.node_id:
                return {**args, "id": passage.node_id}
        return args

    async def tool(self, name: str, args: dict) -> ToolOutcome:
        args = self.resolve_handle(name, args)
        emit("tool_call", step=self.step_id, agent=self.role, tool=name, args=args)
        outcome = await self.ctx.toolbox.call(self.role, name, args, self.thread_id, question=self.question)
        self.ctx.toolbox.cite(outcome, self.evidence, self.role)
        self.outcomes.append(outcome)
        event = {"step": self.step_id, "agent": self.role, "tool": name, "args": args, "ok": outcome.ok,
                 "summary": outcome.summary(), "cites": outcome.cites, "ms": outcome.ms}
        if outcome.guard:
            event["guarded"] = outcome.guard
            emit("guard", stage="content", step=self.step_id, tool=name, findings=outcome.guard)
        self.events.append(event)
        emit("tool_result", **event)
        return outcome

    # ------------------------------------------------------------------ facts, for the consistency checks
    def facts(self) -> dict:
        nodes, impacted, used, missing = {}, [], [], []
        for o in self.outcomes:
            if not o.ok:
                if o.error.get("code") == "not_found":
                    missing.append({"tool": o.tool, "args": o.args, "message": o.error.get("message")})
                continue
            d = o.data
            items = (d if o.tool == "find_nodes" else d.get("items", []) if o.tool in ("impact", "dependencies")
                     else [d] if o.tool == "get_node" else [])
            for i in items:
                if i.get("layer") == "data" and i.get("kind") in ("table", "view", "column"):
                    nodes[i["id"]] = i.get("name")
            if o.tool == "impact":
                impacted += [i["id"] for i in d["items"] if i["id"] not in impacted]
            if o.tool == "describe_table":
                used.append(d["name"])
            if o.tool == "run_select":
                try:
                    tree = sqlglot.parse_one(o.args.get("sql", ""), read="postgres")
                    used += [t.name for t in tree.find_all(exp.Table) if t.name]
                except sqlglot.errors.SqlglotError:
                    pass
        return {"nodes": nodes, "impacted": impacted[:50], "sandbox_used": sorted(set(used)), "not_found": missing}

    def summary_text(self) -> str:
        """What the tools returned, as cited bullets: the rule-based report, and the fallback when a model
        stops without a report."""
        lines = []
        for o in self.outcomes:
            if not o.ok:
                lines.append(f"- `{o.tool}` found nothing: {o.error.get('message')}")
                continue
            d = o.data
            if o.tool == "search":
                lines += [f"- `{h['symbol']}` ({h['layer']} {h['kind']}, `{h['path']}` lines {h['start_line']}-"
                          f"{h['end_line']}) [{h['cite']}]" for h in d["hits"][:4] if h.get("cite")]
            elif o.tool in ("impact", "dependencies"):
                verb = "may be affected" if o.tool == "impact" else "is depended on"
                by_layer: dict[str, list[str]] = {}
                for i in d["items"][:80]:
                    tag = f"`{i['name']}` ({i['kind']}, {i['confidence']})" + (f" [{i['cite']}]" if i.get("cite") else "")
                    by_layer.setdefault(i["layer"], []).append(tag)
                lines.append(f"- {d['total']} objects {verb} from `{d['node']}` [{d['cite']}]:")
                lines += [f"  - {layer}: " + "; ".join(tags) for layer, tags in by_layer.items()]
            elif o.tool == "describe_table":
                cols = ", ".join(f"`{c['name']}`" for c in d["columns"])
                lines.append(f"- `{d['name']}` ({d['kind']}) has {d['rows']} rows and the columns {cols} [{d['cite']}]")
            elif o.tool == "run_select":
                lines.append(f"- The query `{o.args.get('sql', '')}` returned {json.dumps(d['rows'][:5], default=str)}"
                             f" [{d['cite']}]")
            elif o.tool == "list_tables" and not any(x.tool == "describe_table" and x.ok for x in self.outcomes):
                lines.append(f"- The sample database ({d['system']}) holds: "
                             + ", ".join(f"`{t['name']}`" for t in d["tables"]) + f" [{d['cite']}]")
        return "\n".join(lines) or "- The tools returned nothing for this goal."


# ---------------------------------------------------------------------------------------- ReAct with a model

async def react(run: StepRun, question: str, goal: str, prior: str, systems: list[str] | None) -> str:
    ctx = run.ctx
    run.question = question
    schemas = ctx.toolbox.schemas(run.role)
    source_only = bool(systems and not set(systems) & set(ctx.sandbox_catalogs))
    if source_only:
        schemas = [s for s in schemas if s['function']['name'] not in {'list_tables', 'describe_table', 'run_select'}]
    messages = [{"role": "system", "content": ctx.prompt(ROLE_PROMPT[run.role])},
                {"role": "user", "content": (
                    f"Question from the user: {question}\nYour goal: {goal}\n"
                    f"Systems to look in: {', '.join(systems) if systems else 'all'}\n"
                    + ("This scope has source definitions only, no queryable sample database. Use search and source inspection.\n" if source_only else "")
                    + (f"What the team found so far:\n{prior}\n" if prior else "")
                    + "Cite handles exactly as the tool output gives them, for example [S3].")}]
    budget, used, trace_reminded, tool_reminded = ctx.cfg.max_tool_calls, 0, False, False
    needs_trace = (ctx.use_knowledge_graph and run.role in {"code_analyst", "impact_analyst", "data_analyst"}
                   and bool(TRACE_REQUEST.search(question)))

    def trace_checked():
        return any(o.ok and o.tool in {"dependencies", "trace_lineage", "impact", "inspect_asset"} for o in run.outcomes)

    async def check_source_trace() -> bool:
        """One source-backed graph check within the existing budget, never a guessed node ID."""
        nonlocal used
        from eai.source_evidence import named_assets

        # Exact, unique user-named assets are resolved from real indexed metadata before
        # related search hits. The resulting inspection still uses normal hooks/budget/audit.
        candidates = named_assets(ctx.graph, question,
                                  set(ctx.settings.sources_for(systems)) if systems else None)
        for outcome in run.outcomes:
            if not outcome.ok:
                continue
            entries = (outcome.data.get("hits", []) if outcome.tool == "search" else
                       outcome.data if outcome.tool == "find_nodes" else
                       [outcome.data] if outcome.tool == "get_node" else [])
            for entry in entries:
                nid = entry.get("node_id") or entry.get("id")
                if nid in ctx.graph.graph and ctx.graph.graph.nodes[nid].get("kind") in {
                    "endpoint", "method", "class", "field", "table", "visual", "measure", "column", "procedure", "view", "package",
                }:
                    if systems and ctx.graph.graph.nodes[nid].get("source") not in ctx.settings.sources_for(systems):
                        continue
                    candidates.append(nid)
        if not candidates:
            return False
        # Prefer the object actually named in the question over an earlier, related result.
        original_rank = {nid: i for i, nid in enumerate(candidates)}
        def named(nid):
            label = ctx.graph.graph.nodes[nid].get("name", "").split(".")[-1].strip("[]")
            match = re.search(r"(?<!\w)" + re.escape(label) + r"(?!\w)", question, re.I) if len(label) > 3 else None
            return (not bool(match), match.start() if match else original_rank[nid])
        candidates.sort(key=named)
        name = "inspect_asset" if "inspect_asset" in ctx.toolbox._schemas else "dependencies"
        args = {"id": candidates[0], "focus": question[:500]} if name == "inspect_asset" else {"id": candidates[0], "depth": 12}
        call_id = f"source-trace-{run.step_id}-{used}"
        outcome = await run.tool(name, args)
        run.events[-1]["selection"] = "source_trace_check"
        messages.extend([{"role": "assistant", "content": None, "tool_calls": [{"id": call_id,
            "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]},
            {"role": "tool", "tool_call_id": call_id, "content": outcome.for_model()}])
        used += 1
        return True

    if run.role == "impact_analyst" and ctx.use_knowledge_graph:
        # A change question is answered by the dependency walk from the object it names: run that walk first,
        # from the exact graph node, instead of hoping the model gets there within its tool budget.
        from eai.source_evidence import change_target

        sources = set(ctx.settings.sources_for(systems)) if systems else None
        start = change_target(ctx.graph, question, sources) or change_target(ctx.graph, goal, sources)
        if start is not None:
            name = "dependencies" if UPSTREAM.search(question) else "impact"
            args = {"id": start}
            outcome = await run.tool(name, args)
            run.events[-1]["selection"] = "change_target_walk"
            call_id = f"walk-{run.step_id}"
            messages.extend([{"role": "assistant", "content": None, "tool_calls": [{"id": call_id,
                "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]},
                {"role": "tool", "tool_call_id": call_id, "content": outcome.for_model()}])
            used += 1

    while True:
        if needs_trace and not trace_checked() and (used == 1 or used == budget - 1):
            await check_source_trace()
        last_turn = used >= budget
        turn, record = await ctx.ask(run.role, messages, schemas, "none" if last_turn else "auto")
        run.calls.append({**record, "step": run.step_id})
        if not turn.tool_calls or last_turn:
            if not last_turn and not trace_reminded and needs_trace and not trace_checked():
                if await check_source_trace():
                    trace_reminded = True
                    continue
                # One bounded reminder when a source-tracing task stops at a search excerpt.
                # The model still chooses the exact object/tool; no expected answer is injected.
                messages += [turn.assistant_message(), {"role": "user", "content": (
                    "This goal asks for a multi-step source or call path. You have not checked a graph walk yet. "
                    "Use a node_id from search or find_nodes, then dependencies for the upstream path. "
                    "Use trace_lineage for producers/ETL. Keep uncertain links uncertain, and say if coverage ends. "
                    "Do not stop at a wrapper merely because its direct call is visible.")}]
                trace_reminded = True
                continue
            if not last_turn and not run.outcomes and not tool_reminded:
                # Starting from the seed search's list, a model sometimes reports without opening anything:
                # one reminder to read the source before answering (it still chooses what to read).
                messages += [turn.assistant_message(), {"role": "user", "content": (
                    "You have not called a tool yet. The list you were given only names passages. Open the ones "
                    "that answer your goal (get_passage or inspect_asset with its id), or search with your own "
                    "words, then report from what the tools return.")}]
                tool_reminded = True
                continue
            return turn.content.strip()
        messages.append(turn.assistant_message())
        for tc in turn.tool_calls:
            if used >= budget:
                content = json.dumps({"error": {"code": "budget", "message": "Tool budget used up; write your report."}})
            else:
                try:
                    args = json.loads(tc.arguments or "{}")
                except ValueError:
                    args = None
                if not isinstance(args, dict):
                    content = json.dumps({"error": {"code": "invalid_arguments", "message": "Arguments must be a JSON object."}})
                else:
                    content = (await run.tool(tc.name, args)).for_model()
                used += 1
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": content})


# ---------------------------------------------------------------------------------------- rules, no model

async def rules_code(run: StepRun, question: str, goal: str, systems) -> None:
    await run.tool("search", {"query": goal[:500], "top_k": 5, **({"systems": systems} if systems else {})})


async def rules_data(run: StepRun, question: str, goal: str, systems) -> None:
    boxes = list(run.ctx.sandbox_catalogs) or [None]
    scoped = [s for s in boxes if s in (systems or [])] or boxes
    tables: dict[str, tuple[str, str | None]] = {}  # lower-case name -> (name, system)
    for system in scoped[:2]:
        catalog = await run.tool("list_tables", {"system": system} if system else {})
        if catalog.ok:
            for t in catalog.data["tables"]:
                tables.setdefault(t["name"].lower(), (t["name"], catalog.data.get("system")))
    if not tables:
        return
    wanted: list[tuple[str, str | None]] = []
    for name in object_names(goal, question):
        parts = [p.lower() for p in name.split(".")]
        hit = next((tables[p] for p in reversed(parts) if p in tables), None)
        if hit and hit not in wanted:
            wanted.append(hit)
    words = {w.strip("?,.()`'\"").lower() for w in f"{goal} {question}".split()}
    wanted += [tables[w] for w in words if w in tables and tables[w] not in wanted]
    counting = bool(COUNT_WORDS.search(question))
    for name, system in wanted[:2]:
        where = {"system": system} if system else {}
        described = await run.tool("describe_table", {"name": name, **where})
        if not (counting and described.ok):
            continue
        named_cols = [c["name"] for c in described.data["columns"] if c["name"].lower() in words
                      or f"{name}.{c['name']}".lower() in question.lower()]
        if named_cols:  # how many rows have a value in the columns the question names
            counts = ", ".join(f"COUNT(NULLIF(TRIM(CAST({c} AS TEXT)), '')) AS with_{c}" for c in named_cols[:3])
            await run.tool("run_select", {"sql": f"SELECT COUNT(*) AS total_rows, {counts} FROM {name}", **where})


async def rules_impact(run: StepRun, question: str, goal: str, systems) -> None:
    start = None
    for name in object_names(goal, question):
        found = await run.tool("find_nodes", {"query": name, "limit": 5})
        q = name.lower()
        exact = [n for n in (found.data if found.ok else [])
                 if (n["name"] or "").lower() == q or (n["name"] or "").lower().endswith("." + q)]
        if exact:
            start = exact[0]["id"]
            break
    if start is None:
        hits = await run.tool("search", {"query": goal[:500], "top_k": 5, **({"systems": systems} if systems else {})})
        start = next((h["node_id"] for h in (hits.data or {}).get("hits", []) if h.get("node_id")), None)
    if start:
        await run.tool("dependencies" if UPSTREAM.search(question) else "impact", {"id": start})


RULES = {"code_analyst": rules_code, "data_analyst": rules_data, "impact_analyst": rules_impact,
         "single_agent": rules_impact}


async def verified_data_step(run: StepRun, ask: str, systems: list[str] | None) -> tuple[str, str]:
    """A data step as a verified data answer (Phase 4): one checked SELECT, written up from its result, every
    number traced to it. Queries run through the team's run_select tool, on the database whose schema the
    model saw, so the hooks (permission, budget, data role, audit) and the evidence handles apply.

    Returns (text, how). ("", "") when it cannot answer (no sample database in scope, no query the sandbox
    accepts): the specialist then works the step its usual way. ("", NO_MODEL) when no free model answered:
    the step goes to its rule-based recipe without asking the chain again."""
    from eai.sandbox import QueryResult, SandboxError

    boxes = run.ctx.settings.sandboxes(built_only=True)
    if not boxes or not run.ctx.sandbox_catalogs:
        return "", ""
    in_scope = [s for s in (systems or []) if s in boxes]
    if systems and not in_scope:  # the step is about systems with no sample database: not this path's question
        return "", ""

    async def run_sql(sql: str, system: str) -> QueryResult:
        o = await run.tool("run_select", {"sql": sql, "max_rows": 200, "system": system})
        if not o.ok:
            raise SandboxError(o.error.get("code") or "invalid_sql", o.error.get("message") or "The query was refused.")
        d = o.data
        return QueryResult(columns=d["columns"], rows=d["rows"], truncated=d["truncated"], executed_sql=d["executed_sql"])

    try:
        ans = await run.ctx.data_answers.ask(ask, in_scope[0] if len(in_scope) == 1 else None, run_sql=run_sql,
                                             candidates=in_scope or None)
    except (KeyError, SandboxError):  # nothing to pick from, or the catalog could not be read
        return "", ""
    for c in ans.calls:
        run.calls.append({"purpose": f"{run.role}:{c.get('purpose')}", "ms": c.get("ms"), "step": run.step_id,
                          **{k: c.get(k) for k in ("served_by", "served_by_verified_free", "cost_reported", "usage",
                                                    "chain_position")}})
    if ans.how == "none":
        return "", NO_MODEL
    if ans.refused:  # a hook refused it (no data role, budget used up): say so; another way would be refused too
        return ans.text, f"verified data answer: refused ({ans.refused})"
    if ans.status == "error":
        return "", ""
    if ans.status == "unanswerable":  # cite the catalog the verdict rests on
        catalog = await run.tool("list_tables", {"system": ans.system})
        handle = catalog.cites[0] if catalog.ok and catalog.cites else None
        return ans.text + (f" [{handle}]" if handle else ""), NOT_IN_DATA
    handle = next((h for o in reversed(run.outcomes) if o.tool == "run_select" and o.ok for h in o.cites), None)
    if ans.status == "not_verified":  # do not pass on numbers no query produced: the result, written by code
        text = (run.ctx.data_answers.plain_answer(ans) + "\n(The model's answer had numbers not in the query result: "
                + ", ".join(f"{n:g}" for n in ans.untraced) + "; the result is shown instead.)")
    else:
        text = ans.text
    if handle:
        text = text.replace("[Q1]", f"[{handle}]") if "[Q1]" in text else f"{text} [{handle}]"
    return text, f"verified data answer ({ans.status})"


NO_MODEL = "no free model for the data step"
NOT_IN_DATA = "verified data answer: not in the data"


async def work_step(ctx: AgentContext, role: str, step_id: str, question: str, goal: str, prior: str,
                    systems: list[str] | None, evidence: dict, thread_id: str | None = None) -> tuple[StepRun, str, str]:
    """Run one step: with the model when there is one, else (or if no free model can answer) by rules."""
    run = StepRun(ctx, role, step_id, evidence, thread_id)
    run.question = question
    text, how = "", "rules"
    if role == "data_analyst" and ctx.llm is not None and ctx.data_answers is not None:
        # Preserve the user's dataset, period and business meaning; a planner's shortened goal
        # must not silently turn a warehouse question into an OLTP query.
        text, how = await verified_data_step(run, question, systems)
    if how == NO_MODEL:  # the chain was just tried for this step: go to the rule-based recipe
        how = "rules (no free model could answer the data step)"
    elif how == NOT_IN_DATA:
        # "The sample database does not hold it" settles a data question only. The same step may be about an
        # ETL package, a report or code (Phase 5, development cases W17 and W18): look in the sources too.
        try:
            note = f"The sample database was checked first: {text}"
            more = await react(run, question, goal, f"{prior}\n{note}" if prior else note, systems)
            if more:
                text, how = more, "model (after the data step found nothing in the sample database)"
        except LLMUnavailable:
            pass  # the data step's verdict stands
    elif not text and ctx.llm is not None:
        try:
            text, how = await react(run, question, goal, prior, systems), "model"
        except LLMUnavailable as exc:
            how = f"rules (no free model could answer: {unavailable(exc)})"
    if not run.outcomes and not how.startswith(("model", "verified data answer")):
        await RULES[role](run, question, goal, systems)
    if not text:
        text = run.summary_text()
        if how == "model":
            how = "model (report written from the tool results)"
    return run, text, how
