"""Verified data answers (signature challenge B): a plain-English question becomes one checked, read-only
SELECT on a sample database, and the answer's numbers are traced back to that query's result.

The steps, in order:
  1. schema linking (code): the tables whose names or columns the question mentions, the join keys the
     database declares (foreign keys, read from the dependency graph) and a sample row of each;
  2. the free model writes one SELECT, or says the database does not hold what is asked;
  3. the sandbox checks and runs it (SELECT only, known tables, row cap, time limit); a refused or failed
     query goes back to the model with the error, at most twice;
  4. the free model writes the answer from the result, citing it as [Q1];
  5. code finds every number in the answer and looks for it in the result. An answer with a number the
     result does not hold is sent back once; if it still has one, it is shown as not verified, with the
     numbers listed. Without a model for step 4, the answer is written from the result by code.

Code decides what runs and what counts as verified; the model only writes the SQL and the sentences.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from eai.agents.prompts import AgentPrompt
from eai.agents.state import json_object
from eai.config import PROJECT_ROOT, SandboxConfig, Settings
from eai.named_filters import resolve as resolve_filters
from eai.named_filters import verify as verify_filters
from eai.sandbox import QueryResult, SandboxDB, SandboxError

PROMPTS = PROJECT_ROOT / "prompts" / "agents"
MAX_REPAIRS = 2
# refused by a hook, or an error no other query can fix: stop at once rather than ask the model again
STOP_CODES = {"needs_data_role", "budget_exhausted", "not_permitted", "approval_required", "unavailable",
              "unknown_system", "ambiguous_system"}
RESULT_ROWS_TO_MODEL = 50
SCHEMA_TABLES = 8

_NUM = re.compile(r"(?<![\w.])(-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)(\s*(?:million|thousand|billion)\b)?", re.I)
_SCALE = {"thousand": 1e3, "million": 1e6, "billion": 1e9}
_LIST_MARK = re.compile(r"(?m)^\s*\d+[.)]\s")
_WORD = re.compile(r"[A-Za-z]+")
_CAMEL = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")


# ------------------------------------------------------------------ numbers
def numbers_in(text: str) -> list[float]:
    out = []
    for m in _NUM.finditer(_LIST_MARK.sub(" ", text or "")):
        try:
            out.append(float(m.group(1).replace(",", "")) * _SCALE.get((m.group(2) or "").strip().lower(), 1))
        except ValueError:
            continue
    return out


def _numeric(v) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int | float):
        return float(v)
    try:
        return float(str(v))
    except ValueError:
        return None


def _matches(n: float, v: float) -> bool:
    """n, as written in an answer, is v from the result (exactly, or rounded as people round)."""
    if abs(n - v) <= max(0.005, 1e-9 * abs(v)):
        return True
    for digits in (0, 1, 2):  # 172076.47 written as 172,076 or 172,076.5
        if round(v, digits) == n:
            return True
    return abs(v) >= 1e4 and abs(n - v) <= 0.005 * abs(v)  # 22.8 million for 22,768,352.25


def untraced_numbers(text: str, question: str, rows: list[list]) -> list[float]:
    asked = numbers_in(question)
    values = [x for r in rows for c in r if (x := _numeric(c)) is not None]
    # digits inside a text value count too: "48" when the result names "despatch tape 48mmx75m"
    values += [n for r in rows for c in r if isinstance(c, str) and _numeric(c) is None for n in numbers_in(c)]
    values.append(float(len(rows)))  # "five customers" written as 5: the row count is in the result too
    return [n for n in numbers_in(text) if not any(_matches(n, a) for a in asked)
            and not any(_matches(n, v) for v in values)]


# ------------------------------------------------------------------ schema linking
def _singular(w: str) -> str:
    w = w.lower()
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith(("ses", "xes")) and len(w) > 4:
        return w[:-2]
    if w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        return w[:-1]
    return w


def _name_words(name: str) -> set[str]:
    return {_singular(w) for w in _CAMEL.findall(name.replace("_", " ")) if len(w) > 1} | {_singular(name)}


@dataclass
class Linked:
    tables: list[dict]
    joins: list[str]
    text: str


def link_schema(db: SandboxDB, question: str, joins: list[tuple[str, str, str, str]], limit: int = SCHEMA_TABLES,
                samples: bool = True) -> Linked:
    """The tables (with columns, row counts and, if samples, one sample row) a question is most likely about."""
    from eai.query_semantics import domain, logical_names, warehouse_tables

    objs = db.objects()
    requested, warehouse, logical = domain(db, question), warehouse_tables(db), logical_names(db)
    if requested is None and warehouse:
        # The warehouse rows were added beside the system's own database: a question that does not ask for the
        # warehouse is shown the transactional tables ("invoices issued in 2014" counts invoices, not sale lines).
        requested = "transactional"
    if requested:
        objs = [o for o in objs if (o["name"].lower() in warehouse) == (requested == "warehouse")]
    words = {_singular(w) for w in _WORD.findall(question)}
    total_cols = sum(len(o["columns"]) for o in objs)
    scored = []
    for o in objs:
        name_hits = len(_name_words(o["name"]) & words)
        col_hits = sum(1 for c in o["columns"] if _name_words(c["name"]) & words)
        scored.append((3 * name_hits + col_hits, o["rows"], o))
    if total_cols <= 120:  # a small database: show all of it
        picked = [o for _, _, o in scored]
    else:
        scored.sort(key=lambda x: (-x[0], -x[1]))
        picked = [o for s, _, o in scored[:limit] if s > 0] or [o for _, _, o in scored[:limit]]
        names = {o["name"].lower() for o in picked}
        for a, _, b, _ in joins:  # lookup tables one join away from the best matches (names behind keys)
            for x, y in ((a, b), (b, a)):
                if x.lower() in {p["name"].lower() for p in picked[:3]} and y.lower() not in names:
                    extra = next((o for o in objs if o["name"].lower() == y.lower()), None)
                    if extra and len(picked) < limit + 3:
                        picked.append(extra)
                        names.add(y.lower())
    names = {o["name"].lower() for o in picked}
    shown_joins = [f"{a}.{ca} = {b}.{cb}" for a, ca, b, cb in joins if a.lower() in names and b.lower() in names]
    lines = []
    for o in picked:
        cols = ", ".join(f"{c['name']} {c['type'] or ''}".strip() for c in o["columns"])
        lines.append(f"{o['kind']} {o['name']} ({o['rows']} rows): {cols}")
        if o['name'].lower() in logical:
            lines.append(f"  Warehouse source: {logical[o['name'].lower()]} (physical sandbox name: {o['name']}).")
        try:
            sample = db.describe(o["name"], 1)["sample_rows"] if samples else []
        except SandboxError:
            sample = []
        if sample:
            shown = [str(v)[:40] for v in sample[0]]
            lines.append("  e.g. " + json.dumps(shown, ensure_ascii=False)[:400])
    if shown_joins:
        lines.append("Join keys: " + "; ".join(dict.fromkeys(shown_joins)))
    return Linked(tables=[o["name"] for o in picked], joins=shown_joins, text="\n".join(lines))


def graph_joins(graph, sandbox_tables: set[str], sources: set[str] | None) -> list[tuple[str, str, str, str]]:
    """Foreign keys between sandbox tables, from the graph's column 'references' edges, in sandbox spelling."""
    if graph is None:
        return []
    case = {t.lower(): t for t in sandbox_tables}
    out = []
    g = graph.graph
    for s, d, data in g.edges(data=True):
        if data.get("type") != "references" or not s.startswith("data:column:") or not d.startswith("data:column:"):
            continue
        if sources and g.nodes[s].get("source") not in sources:
            continue
        sp, dp = s.split(":", 2)[2].split("."), d.split(":", 2)[2].split(".")
        if len(sp) < 2 or len(dp) < 2 or sp[-2] not in case or dp[-2] not in case:
            continue
        out.append((case[sp[-2]], sp[-1], case[dp[-2]], dp[-1]))
    return out


# ------------------------------------------------------------------ the service
@dataclass
class DataAnswer:
    question: str
    system: str
    status: str  # verified | not_verified | unanswerable | error
    text: str
    sql: str = ""
    columns: list[str] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)
    truncated: bool = False
    untraced: list[float] = field(default_factory=list)
    refused: str = ""  # the code of a refusal that stopped the query (a hook, or an unfixable error)
    attempts: list[dict] = field(default_factory=list)  # every query tried, with the sandbox's verdict
    schema_tables: list[str] = field(default_factory=list)
    checked_filters: list[str] = field(default_factory=list)
    calls: list[dict] = field(default_factory=list)  # model calls: purpose, served by, cost reported
    warnings: list[str] = field(default_factory=list)  # why the rows may not answer the question as asked
    seconds: float = 0.0
    how: str = "model"
    metric: dict | None = None

    def public(self) -> dict:
        return {k: v for k, v in self.__dict__.items()}


class DataAnswerService:
    def __init__(self, settings: Settings, llm=None, graph=None, prompts: Path = PROMPTS):
        self.settings, self.llm, self.graph = settings, llm, graph
        self.sql_prompt = AgentPrompt.load(prompts / "data_sql.yaml")
        self.writer_prompt = AgentPrompt.load(prompts / "data_writer.yaml")

    def boxes(self) -> dict[str, SandboxConfig]:
        return self.settings.sandboxes(built_only=True)

    def joins(self, system: str):
        from eai.query_semantics import declared_joins

        return declared_joins(self.graph, self.db(system), set(self.settings.systems().get(system, [])) or None)

    def validate_query(self, sql: str, system: str | None, question: str = "") -> str:
        from eai.query_semantics import validate

        if not system:
            holding = []
            for name in self.boxes():
                try:
                    self.db(name).check(sql)
                    holding.append(name)
                except SandboxError:
                    continue
            if len(holding) != 1:
                return ""  # the MCP server reports ambiguity/invalid SQL; do not guess a system
            system = holding[0]
        if system not in self.boxes():
            raise SandboxError("unknown_system", f"No built sample database for {system}.")
        db = self.db(system)
        checked = validate(db, sql, question, self.joins(system))
        verify_filters(db, checked, resolve_filters(db, question, self.boxes()[system].filter_dimensions))
        return checked

    def db(self, system: str) -> SandboxDB:
        """One SandboxDB per system: its catalog (with row counts) is read once."""
        cache = self.__dict__.setdefault("_dbs", {})
        if system not in cache:
            cfg = self.boxes()[system]
            cache[system] = SandboxDB(cfg.database, cfg.max_rows, cfg.timeout_ms, cfg.dialect)
        return cache[system]

    def pick_system(self, question: str, system: str | None, candidates: list[str] | None = None) -> str:
        """The system asked for; else the one sample database the question names ("Wide World Importers" names
        wideworldimporters); else, of the built sample databases (within candidates, if given), the one whose
        table names the question mentions most. KeyError when there is none to pick."""
        boxes = {k: v for k, v in self.boxes().items() if not candidates or k in candidates}
        if system:
            if system not in boxes:
                raise KeyError(f"No sample database for system '{system}'. Known: {', '.join(boxes) or 'none'}")
            return system
        if not boxes:
            raise KeyError("No sample database has been built.")
        spelled = re.sub(r"[^a-z0-9]", "", question.lower())
        named = [s for s in boxes if re.sub(r"[^a-z0-9]", "", s.lower()) in spelled]
        if len(named) == 1:  # a name beats table-name overlap: another system may have more "customer" tables
            return named[0]
        words = {_singular(w) for w in _WORD.findall(question)}
        best = max(boxes, key=lambda s: sum(bool(_name_words(o["name"]) & words) for o in self.db(s).objects()))
        return best

    async def _ask_model(self, purpose: str, messages: list[dict], calls: list[dict], max_tokens: int = 1200) -> str:
        t0 = time.perf_counter()
        limit = max(max_tokens, self.settings.llm.max_tokens)
        if hasattr(self.llm, "complete"):
            text = await self.llm.complete(messages, self.settings.llm.temperature, limit)
        else:  # a client with tool calling only (the agents' interface): ask without tools
            text = (await self.llm.chat(messages, self.settings.llm.temperature, limit, None, "none")).content
        last = dict(getattr(self.llm, "last_call", {}) or {})
        calls.append({"purpose": purpose, "ms": int((time.perf_counter() - t0) * 1000),
                      **{k: last.get(k) for k in ("served_by", "served_by_verified_free", "cost_reported", "usage",
                                                  "chain_position")}})
        return text or ""

    async def ask(self, question: str, system: str | None = None, run_sql=None,
                  candidates: list[str] | None = None, *, metric: str | None = None,
                  period_start: date | None = None, period_end: date | None = None) -> DataAnswer:
        """run_sql: an async callable (sql, system) that runs one SELECT on that system's sample database and
        returns a QueryResult, raising SandboxError when refused. The agent team passes its own, so every query
        goes through its hooks (permission, budget, data role, audit); sample rows are then left out of the
        schema the model sees. candidates: the systems the question may use (its scope)."""
        from eai.llm.client import LLMUnavailable
        from eai.operations import choose_metric, metric_context, route_metric

        t0 = time.perf_counter()
        curated = choose_metric(self.settings, question, system, candidates, metric)
        if curated is not None:
            return await self._metric_answer(question, curated, run_sql, period_start, period_end, t0)
        routed = route_metric(self.settings, question, system, candidates) if metric is None else None
        if routed and period_start is None and period_end is None:
            return await self._metric_answer(question, routed.curated, run_sql, routed.start, routed.end, t0, routed.limit)
        if period_start is not None or period_end is not None:
            raise ValueError("Date filters require a defined business metric.")
        system = self.pick_system(question, system, candidates)
        db = self.db(system)
        linked = link_schema(db, question, self.joins(system),
                             samples=run_sql is None)
        ans = DataAnswer(question=question, system=system, status="error", text="", schema_tables=linked.tables)
        try:
            filters = resolve_filters(db, question, self.boxes()[system].filter_dimensions)
        except SandboxError as exc:
            ans.text, ans.refused = str(exc), exc.code
            return self._done(ans, t0)
        if self.llm is None:
            ans.text, ans.how = "No free model is configured, so the question cannot be turned into SQL.", "none"
            return self._done(ans, t0)
        filter_context = "\n".join(f.instruction() for f in filters)
        bound_filters = f"\n\nRequired named filters from the database:\n{filter_context}" if filters else ""
        from eai.guides import sql_notes

        # The team's onboarding guide: which status filter, grain and unit give the documented number.
        notes = sql_notes(self.settings, system)
        bound_filters += f"\n\nThe team's guide to this data (conventions and traps):\n{notes}" if notes else ""
        def opening(schema: Linked) -> list[dict]:
            return [{"role": "system", "content": self.sql_prompt.system()},
                    {"role": "user", "content": f"Question: {question}\nSystem: {system}\n\nSchema:\n{schema.text}\n\n"
                                              f"Versioned business definitions:\n{metric_context(self.settings, system)}"
                                              f"{bound_filters}"}]

        messages = opening(linked)
        widened = False
        result: QueryResult | None = None
        try:
            for attempt in range(MAX_REPAIRS + 1):
                reply = await self._ask_model("sql" if attempt == 0 else "sql-repair", messages, ans.calls)
                plan = json_object(reply) or {}
                if plan.get("answerable") is False and not widened and len(linked.tables) < len(db.objects()):
                    # The model saw only a shortlist, and the table that records the answer can be missing from it
                    # when the question does not use its name ("completed orders" lives in bi_v_sales). Before
                    # saying the database does not record it, show a shortlist twice as long and ask once more.
                    widened = True
                    ans.attempts.append({"sql": "", "ok": False, "code": "unanswerable_on_shortlist",
                                         "error": str(plan.get("reason") or "")[:300]})
                    linked = link_schema(db, question, self.joins(system), limit=2 * SCHEMA_TABLES,
                                         samples=run_sql is None)
                    ans.schema_tables = linked.tables
                    messages = opening(linked)
                    continue
                if plan.get("answerable") is False:
                    ans.status = "unanswerable"
                    ans.text = (f"The {system} sample database does not record that: "
                                f"{plan.get('reason') or 'no table or column holds it'}.")
                    return self._done(ans, t0)
                sql = str(plan.get("sql") or "").strip()
                try:
                    if not sql:
                        raise SandboxError("invalid_sql", "The reply held no SQL query.")
                    self.validate_query(sql, system, question)
                    result = await run_sql(sql, system) if run_sql is not None else db.select(sql)
                    tie = await self._hidden_tie(sql, system, question, run_sql, db)
                    if tie and attempt < MAX_REPAIRS:
                        raise SandboxError("hidden_tie", tie)
                    if tie:  # still tied after the repairs: keep the rows, but the answer is not verified
                        ans.warnings.append(tie)
                    ans.attempts.append({"sql": sql, "ok": True, "rows": len(result.rows)})
                    ans.sql = sql
                    ans.checked_filters = [f.label for f in filters]
                    break
                except SandboxError as exc:
                    result = None
                    ans.attempts.append({"sql": sql, "ok": False, "code": exc.code, "error": str(exc)[:300]})
                    if exc.code in STOP_CODES:  # refused by a hook, or unfixable: another query will not help
                        ans.text, ans.refused = f"The query was not run: {exc}", exc.code
                        return self._done(ans, t0)
                    messages += [{"role": "assistant", "content": reply},
                                 {"role": "user", "content": f"The sandbox did not run it ({exc.code}): {exc}. "
                                                             "Write a corrected query in the same JSON format."}]
        except LLMUnavailable as exc:
            ans.text, ans.how = f"No free model could write the query: {str(exc)[:200]}", "none"
            return self._done(ans, t0)
        if result is None:
            ans.text = ("No query enforced the requested named filters." if any(
                a.get("code") == "missing_named_filter" for a in ans.attempts)
                else "No query that the sandbox accepts could be written for this question.")
            return self._done(ans, t0)
        ans.columns, ans.rows, ans.truncated = result.columns, result.rows, result.truncated
        await self._write(ans, question)
        if ans.warnings and ans.status == "verified":
            # The numbers trace to the rows, but the rows do not answer the question as asked.
            ans.status = "not_verified"
            ans.text += "\n\nNot verified: " + " ".join(ans.warnings)
        return self._done(ans, t0)

    async def _hidden_tie(self, sql: str, system: str, question: str, run_sql, db: SandboxDB) -> str | None:
        """When a superlative question's query keeps one row with LIMIT 1, ask for two: equal values mean a tie."""
        from eai.query_semantics import tie_probe, tie_problem

        probe = tie_probe(sql, question)
        if probe is None:
            return None
        try:
            checked = db.check(probe[0])
            rows = (await run_sql(checked, system) if run_sql is not None else db.select(checked)).rows
        except SandboxError:
            return None
        return tie_problem(rows, probe[1])

    async def _metric_answer(self, question, curated, run_sql, start, end, t0, limit=None) -> DataAnswer:
        from eai.operations import metric_sql

        source, system, key, definition = curated
        self.pick_system(question, system)
        ans = DataAnswer(question=question, system=system, status="error", text="", how="metric definition",
                         metric={"id": key, "title": definition.title, "description": definition.description,
                                 "unit": definition.unit, "source": source})
        ans.sql = metric_sql(definition, start, end)
        if limit is not None:
            import sqlglot

            ans.sql = sqlglot.parse_one(self.db(system).check(ans.sql), read='sqlite').limit(limit).sql(dialect='sqlite')
        ans.metric['parameters'] = {'start': start.isoformat() if start else None,
                                    'end': end.isoformat() if end else None, 'limit': limit}
        try:
            db = self.db(system)
            filters = resolve_filters(db, question, self.boxes()[system].filter_dimensions)
            verify_filters(db, db.check(ans.sql), filters)
            result = await run_sql(ans.sql, system) if run_sql is not None else self.db(system).select(ans.sql)
        except SandboxError as exc:
            ans.text, ans.refused = f"The metric query was not run: {exc}", exc.code
            ans.attempts.append({"sql": ans.sql, "ok": False, "code": exc.code})
            return self._done(ans, t0)
        ans.columns, ans.rows, ans.truncated = result.columns, result.rows, result.truncated
        ans.checked_filters = [f.label for f in filters]
        ans.attempts.append({"sql": ans.sql, "ok": True, "rows": len(result.rows)})
        ans.status = "verified" if not result.truncated else "not_verified"
        ans.text = f"{definition.title} ({definition.unit}). {definition.description}\n\n{self.plain_answer(ans)}"
        return self._done(ans, t0)

    async def _write(self, ans: DataAnswer, question: str) -> None:
        from eai.llm.client import LLMUnavailable

        shown = ans.rows[:RESULT_ROWS_TO_MODEL]
        result_text = json.dumps({"columns": ans.columns, "rows": shown, "row_count": len(ans.rows),
                                  "cut_at_row_limit": ans.truncated or len(ans.rows) > len(shown)}, default=str)
        # A filter ID helped the planner choose rows. It is not a returned measure.
        filter_note = ("\nUse the filter's display name, and leave internal key values out of the answer."
                       if ans.checked_filters else "")
        messages = [{"role": "system", "content": self.writer_prompt.system()},
                    {"role": "user", "content": f"Question: {question}\nSQL [Q1]: {ans.sql}\nResult [Q1]: {result_text}{filter_note}"}]
        try:
            for attempt in range(2):
                text = (await self._ask_model("answer" if attempt == 0 else "answer-revise", messages, ans.calls)).strip()
                if not text:  # some free models spend their whole budget on hidden reasoning and reply with nothing
                    messages.append({"role": "user", "content": "Your reply was empty. Write the answer now."})
                    continue
                missing = untraced_numbers(text, question, ans.rows)
                if not missing:
                    ans.text, ans.status, ans.untraced = text, "verified", []
                    return
                ans.text, ans.untraced = text, missing
                messages += [{"role": "assistant", "content": text},
                             {"role": "user", "content": "These numbers are not in the result: "
                                                         f"{', '.join(f'{n:g}' for n in missing)}. Rewrite the answer "
                                                         "using only numbers that appear in the result."}]
            if ans.text and ans.checked_filters and ans.untraced:
                # Keep the verified filter and query rows when the writer repeats an internal ID or adds an unsupported number.
                summary = 'Checked filters: ' + ', '.join(ans.checked_filters) + '.\n\n'
                ans.text = summary + self.plain_answer(ans)
                ans.status = 'not_verified' if ans.truncated else 'verified'
                ans.how, ans.untraced = 'rules (query rows)', []
            elif ans.text:
                ans.status = "not_verified"
            else:  # the model never wrote an answer: code writes it from the result
                ans.text, ans.status, ans.how, ans.untraced = self.plain_answer(ans), "verified", "rules (no answer text)", []
        except LLMUnavailable:
            ans.text, ans.status, ans.how, ans.untraced = self.plain_answer(ans), "verified", "rules", []

    @staticmethod
    def plain_answer(ans: DataAnswer) -> str:
        """The result written out by code (no model): every number is the result's own."""
        if not ans.rows:
            return "No rows matched the query [Q1]."
        lines = [", ".join(f"{c}: {v}" for c, v in zip(ans.columns, r, strict=False)) for r in ans.rows[:10]]
        more = f"\n(and {len(ans.rows) - 10} more rows)" if len(ans.rows) > 10 else ""
        return "The query returned [Q1]:\n" + "\n".join(f"- {line}" for line in lines) + more

    @staticmethod
    def _done(ans: DataAnswer, t0: float) -> DataAnswer:
        ans.seconds = round(time.perf_counter() - t0, 1)
        return ans


def verified_runner(settings: Settings, rt):
    """For eai.eval.data_eval: answer one case with the service, reported in the scorer's shape."""
    svc = DataAnswerService(settings, rt.answers.llm, rt.graph)

    async def run(case: dict) -> dict:
        a = await svc.ask(case["question"], case["system"])
        # cost_reported says whether the provider reported a cost; the amount is in usage (the client stops a run
        # on any amount above zero). Gemini reports none: those calls are counted, not assumed free.
        costs = [float((c.get("usage") or {}).get("cost") or 0) for c in a.calls if c.get("cost_reported")]
        return {"text": a.text, "status": a.status, "queries": [{"sql": a.sql, "system": a.system}] if a.sql else [],
                "model_calls": len(a.calls), "served_by": sorted({c.get("served_by") or "?" for c in a.calls}),
                "reported_cost_total": sum(costs),
                "calls_without_cost_information": sum(not c.get("cost_reported") for c in a.calls),
                "verified_numbers": not a.untraced, "attempts": a.attempts}
    return run
