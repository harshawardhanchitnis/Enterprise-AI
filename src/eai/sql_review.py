"""Review a SELECT from scope, declared grains, model definitions and sandbox rows."""

from __future__ import annotations

import calendar
import re
from collections import Counter, defaultdict
from datetime import date, timedelta

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

from eai.answer.feature_reply import FeatureReply
from eai.data_answers import DataAnswerService, _singular
from eai.guides import sql_notes
from eai.powerbi_dax import DaxError, Expr, Model, field_ref, find_measure, measures, parse_dax, quote, walk
from eai.sandbox import SandboxError

_FENCED = re.compile(r"~~~(?:sql|tsql|sqlite|postgres)?[ \t]*\r?\n(.*?)~~~", re.I | re.S)
_REVIEW = re.compile(r"\b(?:review|check|correct|right|wrong|match|include|counting|fan[s ]?out)\b", re.I)


def sql_from_question(question: str) -> str:
    if match := _FENCED.search(question.replace("```", "~~~")):
        return match[1].strip()
    match = re.search(r"(?im)^[ \t]*(?:SELECT|WITH)\s+", question)
    return question[match.start():].strip() if match else ""


def graph_relations(runtime, system: str) -> dict[str, list[dict]]:
    scope = runtime.settings.sources_for([system]) or set()
    out = defaultdict(list)
    for nid, node in runtime.graph.graph.nodes(data=True):
        if node.get("layer") != "data" or node.get("kind") not in {"table", "view"} or node.get("source") not in scope:
            continue
        name = node["name"].casefold()
        parts = name.split(".")
        for key in {name, parts[-1], ".".join(parts[-2:]), "_".join(parts[-2:])}:
            out[key].append({"id": nid, **node})
    return out


def statement(sql: str, dialect: str) -> exp.Select:
    err = None
    for lang in dict.fromkeys((dialect, "sqlite")):
        try:
            statements = [s for s in sqlglot.parse(sql, read=lang) if s is not None]
            break
        except SqlglotError as exc:  # TokenError too: an unclosed quote
            err = exc
    else:
        raise ValueError("The SQL could not be parsed.") from err
    if len(statements) != 1 or not isinstance(statements[0], exp.Select) or statements[0].args.get("into"):
        raise ValueError("Review runs only a single validated SELECT.")
    return statements[0]


def resolve_table(table: exp.Table, relations: dict, db, objects: dict) -> tuple[str, dict | None]:
    written = ".".join(p.name for p in table.parts)
    candidates = relations.get(written.casefold(), [])
    if len(candidates) > 1:
        raise ValueError(f"Ambiguous table or view {written!r}. Include the schema and database.")
    node = candidates[0] if candidates else None
    if not db:
        if not node:
            raise ValueError(f"No indexed table or view named {written!r}.")
        return written, node
    logical = node["name"] if node else written
    physical = db.sandbox_name(logical)
    prefixed = "_".join(logical.split(".")[-2:])
    options = {v.casefold() for v in (written, physical, prefixed) if v.casefold() in objects}
    if len(options) != 1 or (len(table.parts) > 1 and node is None):
        raise ValueError(f"No unique sandbox table or view for {written!r}.")
    return objects[next(iter(options))]["name"], node


def check_schema(tree: exp.Select, relations: dict, db, objects: dict, evidence: list[str]) -> dict[str, dict]:
    schemas = {}
    nodes = {}
    for scope in traverse_scope(tree):
        for alias, table in scope.sources.items():
            if not isinstance(table, exp.Table):
                continue
            original = table.name
            name, node = resolve_table(table, relations, db, objects)
            if node:
                evidence.append(node.get("passage_id"))
                if scope.expression is tree:
                    nodes[alias.casefold()] = node
            if db:
                cols = [c["name"] for c in objects[name.casefold()]["columns"]]
                if original.casefold() != name.casefold() and not table.alias:
                    table.set("alias", exp.TableAlias(this=exp.to_identifier(original, quoted=True)))
                table.set("this", exp.to_identifier(name, quoted=True))
                table.set("db", None)
                table.set("catalog", None)
            else:
                cols = (node.get("props") or {}).get("columns") or []
            schemas[name.rsplit(".", 1)[-1]] = dict.fromkeys(cols, "UNKNOWN")
    try:
        qualify(tree.copy(), dialect="sqlite", schema=schemas, validate_qualify_columns=True)
    except OptimizeError as exc:
        raise ValueError(f"Unknown or ambiguous column. {exc}") from exc
    return nodes


def conjunction(node):
    if isinstance(node, exp.Paren):
        yield from conjunction(node.this)
    elif isinstance(node, exp.And):
        yield from conjunction(node.this)
        yield from conjunction(node.expression)
    else:
        yield node


def only_predicates(tree) -> list:
    where = tree.args.get("where")
    return list(conjunction(where.this)) if where else []


def date_fix(tree, notes: list[dict]) -> None:
    predicates = only_predicates(tree)
    for p in predicates:
        if not isinstance(p, exp.LT) or not isinstance(p.this, exp.Column) or not isinstance(p.expression, exp.Literal):
            continue
        try:
            end = date.fromisoformat(p.expression.this)
        except ValueError:
            continue
        month_start = end.replace(day=1).isoformat()
        if end.day != calendar.monthrange(end.year, end.month)[1] or not any(
            isinstance(lo, exp.GTE) and lo.this == p.this and isinstance(lo.expression, exp.Literal)
            and lo.expression.this == month_start for lo in predicates
        ):
            continue
        later = (end + timedelta(days=1)).isoformat()
        p.set("expression", exp.Literal.string(later))
        notes.append({"rule": "month_end", "message": f"The exclusive bound {end} omitted the last day. Use < {later}."})


def unit_fix(tree, question: str, notes: list[dict]) -> None:
    if not re.search(r"\b(?:dollars?|usd)\b", question, re.I):
        return
    for projection in list(tree.expressions):
        expr = projection.this if isinstance(projection, exp.Alias) else projection
        if isinstance(expr, exp.Sum) and isinstance(expr.this, exp.Column) and expr.this.name.casefold().endswith("_cents"):
            notes.append({"rule": "units", "message": f"{expr.this.name} stores cents. Divide that total by 100.0 for dollars."})
            expr.replace(exp.Div(this=expr.copy(), expression=exp.Literal.number("100.0")))


def guide_evidence(runtime, system: str) -> list[str]:
    sources = set(runtime.settings.systems().get(system, []))
    return [p.id for p in runtime.store.by_id.values()
            if p.source in sources and p.source.endswith("-guide") and re.search(r"\b(traps|conventions)\b", p.symbol, re.I)]


def aggregate_shape(model: Model, ast: Expr, stack: tuple[str, ...] = ()) -> Expr:
    """Use the count or filter of one simple aggregate. A ratio may have several grains."""
    if ast.kind == "measure":
        name = ast.value.casefold()
        if name in stack or len(stack) == 12 or name not in model.measures:
            raise DaxError("The measure dependencies do not resolve to one aggregate.")
        return aggregate_shape(model, parse_dax(model.measures[name].dax), (*stack, name))
    if ast.kind == "call" and ast.value == "CALCULATE" and ast.args:
        return Expr(ast.kind, ast.value, (aggregate_shape(model, ast.args[0], stack), *ast.args[1:]))
    if ast.kind == "call" and ast.value in {"SUM", "AVERAGE", "DISTINCTCOUNT", "COUNTROWS"}:
        return ast
    raise DaxError("The measure has more than one aggregate or a different filter context.")


def chosen_metric(runtime, svc, system: str, question: str, aliases: dict, evidence: list[str]) -> tuple | None:
    hits = find_measure(measures(runtime.graph, runtime.settings, [system]), question)
    if svc is None or len(hits) != 1:
        return None
    item = hits[0]
    try:
        model = Model(svc, item)
        ast = aggregate_shape(model, parse_dax(item.dax))
        applicable = []
        for n in walk(ast):
            if field := field_ref(n):
                relation = model.relation(field.table)
                matches = [a for a, t in aliases.items() if t.casefold() == relation.casefold()]
                if len(matches) == 1:
                    physical, _ = model.column(field)
                    applicable.append((field, matches[0], physical))
        if not applicable:
            return None
        evidence.append(item.evidence)
    except (ValueError, DaxError):
        return None
    return ast, applicable


_SQL_OPS = {"=": exp.EQ, "==": exp.EQ, "<>": exp.NEQ, "<": exp.LT, "<=": exp.LTE, ">": exp.GT, ">=": exp.GTE}
_SQL_AGG = {"SUM": exp.Sum, "AVERAGE": exp.Avg}


def filtered_columns(tree) -> set[str]:
    return {c.name.casefold() for p in only_predicates(tree) for c in p.find_all(exp.Column)}


def metric_fix(tree, metric: tuple | None, notes: list[dict]) -> None:
    """Make the query agree with the named measure: its CALCULATE filters, its aggregate and its count grain."""
    if metric is None:
        return
    ast, bindings = metric
    for n in walk(ast):
        if n.kind == "binary" and n.value in _SQL_OPS and n.args[1].kind in {"string", "number"}:
            field = field_ref(n.args[0])
            for bi, alias, col in bindings:
                if field != bi or col.casefold() in filtered_columns(tree):
                    continue
                value = n.args[1]
                const = exp.Literal.string(value.value) if value.kind == "string" else exp.Literal.number(value.value)
                tree.where(_SQL_OPS[n.value](this=exp.column(col, table=alias, quoted=True), expression=const), copy=False)
                op = "=" if n.value == "==" else n.value
                shown = repr(value.value) if value.kind == "string" else value.value
                notes.append({"rule": "missing_filter", "message": f"The named report measure filters {col} {op} {shown}."})
        if n.kind == "call" and n.value == "DISTINCTCOUNT" and n.args:
            for bi, alias, col in bindings:
                if field_ref(n.args[0]) == bi:
                    replace_count(tree, alias, col, notes)
    top = ast.args[0] if ast.kind == "call" and ast.value == "CALCULATE" and ast.args else ast
    if top.kind == "call" and top.value in _SQL_AGG and top.args:
        for bi, alias, col in bindings:
            if field_ref(top.args[0]) == bi:
                aggregate_fix(tree, top.value, alias, col, notes)


def aggregate_fix(tree, dax_agg: str, alias: str, col: str, notes: list[dict]) -> None:
    """A measure that sums or averages a column (a 0/1 flag, an amount) is not COUNT(*) or another column."""
    wanted = _SQL_AGG[dax_agg]
    for projection in list(tree.expressions):
        expr = projection.this if isinstance(projection, exp.Alias) else projection
        if isinstance(expr, exp.Count) and isinstance(expr.this, exp.Star) and not expr.find_ancestor(exp.Window):
            expr.replace(wanted(this=exp.column(col, table=alias, quoted=True)))
            notes.append({"rule": "measure_aggregate", "message":
                          f"The named report measure is {dax_agg}({col}). COUNT(*) counts every row instead."})
        elif isinstance(expr, (exp.Sum, exp.Avg)) and isinstance(expr.this, exp.Column) and (
                expr.this.name.casefold() != col.casefold() or not isinstance(expr, wanted)):
            used = f"{'SUM' if isinstance(expr, exp.Sum) else 'AVG'}({expr.this.name})"
            expr.replace(wanted(this=exp.column(col, table=alias, quoted=True)))
            notes.append({"rule": "measure_aggregate", "message":
                          f"The named report measure is {dax_agg}({col}), not {used}."})


def flag_fix(tree, question: str, aliases: dict, db, objects: dict, notes: list[dict]) -> None:
    """A question about "resolved" or "unplanned" rows needs the 0/1 column of that name as a filter."""
    if db is None:
        return
    used = filtered_columns(tree) | {m.get("column", "") for m in notes}
    candidates = []
    for alias, table in aliases.items():
        for c in objects.get(table.casefold(), {}).get("columns", []):
            name = c["name"]
            words = name.replace("_", " ")
            negated = re.search(rf"\b(?:un|non[- ]?|not\s+){re.escape(words)}\b", question, re.I)
            if name.casefold() in used or not (negated or re.search(rf"\b{re.escape(words)}\b", question, re.I)):
                continue
            values = db.select(f"SELECT DISTINCT {quote(name)} FROM {quote(table)} WHERE {quote(name)} IS NOT NULL "
                               "LIMIT 3").rows
            if values and {v[0] for v in values} <= {0, 1}:
                candidates.append((alias, name, 0 if negated else 1))
    if len(candidates) == 1:
        alias, name, value = candidates[0]
        tree.where(exp.EQ(this=exp.column(name, table=alias, quoted=True), expression=exp.Literal.number(value)), copy=False)
        notes.append({"rule": "missing_filter", "column": name.casefold(), "message":
                      f"{name} is a 0/1 flag and the question asks for {'un' if value == 0 else ''}{name.replace('_', ' ')} "
                      f"rows. Filter {name} = {value}."})


def guide_status_fix(tree, question: str, aliases: dict, objects: dict, notes_text: str, notes: list[dict]) -> None:
    fields = re.findall(r"\b(\w*status)\s*=\s*'([A-Za-z][A-Za-z -]{0,40})'", notes_text, re.I)
    predicates = {c.name.casefold() for p in only_predicates(tree) for c in p.find_all(exp.Column)}
    candidates = [(a, col, value) for col, value in dict.fromkeys(fields) if col.casefold() not in predicates
                  and re.search(rf"\b{re.escape(value)}\b", question, re.I)
                  for a, table in aliases.items()
                  if col.casefold() in {c["name"].casefold() for c in objects.get(table.casefold(), {}).get("columns", [])}]
    if len(candidates) == 1:
        alias, col, value = candidates[0]
        tree.where(exp.EQ(this=exp.column(col, table=alias, quoted=True), expression=exp.Literal.string(value)), copy=False)
        notes.append({"rule": "missing_filter", "message": f"The guide applies {col} = {value!r} for this status."})


def replace_count(tree, alias: str, key: str, notes: list[dict]) -> None:
    for n in list(tree.find_all(exp.Count)):
        if isinstance(n.this, exp.Star) and n.find_ancestor(exp.Select) is tree and not n.find_ancestor(exp.Window):
            n.set("this", exp.Distinct(expressions=[exp.column(key, table=alias, quoted=True)]))
            notes.append({"rule": "count_grain", "message": f"COUNT(*) counts rows at the join grain. Count distinct {alias}.{key}."})


def counting_guide(tree, question: str, aliases: dict, svc, system: str, notes: list[dict]) -> None:
    wording = re.search(r"\b(?:number of|how many|counting|count(?: of)?)\s+(?:the\s+)?(?:distinct|different|unique)\s+(\w+)", question, re.I)
    if not wording or svc is None or not tree.args.get("joins"):
        return
    entity = _singular(wording[1].lower())
    hints = sql_notes(svc.settings, system)
    for alias, name in aliases.items():
        if _singular(name.lower()) != entity:
            continue
        columns = [c["name"] for c in svc.db(system).describe(name, 0)["columns"]]
        keys = [k for k in columns if k.lower().replace("_", "") in {entity + "id", "id"}]
        if len(keys) == 1 and (re.search(rf"\b{re.escape(entity)}s?\b", hints, re.I)
                               or any(t.casefold() == name.casefold() and k.casefold() == keys[0].casefold()
                                      for _, _, t, k in svc.joins(system))):
            replace_count(tree, alias, keys[0], notes)


def check_joins(tree, aliases: dict, db, notes: list[dict], joins: list, nodes: dict) -> None:
    for j in list(tree.args.get("joins") or []):
        right, condition = j.this, j.args.get("on")
        if not isinstance(right, exp.Table) or not isinstance(condition, exp.EQ):
            continue
        src, dst = condition.this, condition.expression
        if not isinstance(src, exp.Column) or not isinstance(dst, exp.Column):
            continue
        if src.table.casefold() == right.alias_or_name.casefold():
            src, dst = dst, src
        if dst.table.casefold() != right.alias_or_name.casefold():
            continue
        pair = aliases.get(src.table.casefold()), aliases.get(dst.table.casefold())
        if any(p is None for p in pair):
            continue
        key_pair = frozenset({(pair[0].casefold(), src.name.casefold()), (pair[1].casefold(), dst.name.casefold())})
        declared = any(key_pair == frozenset({(a.casefold(), ca.casefold()), (b.casefold(), cb.casefold())})
                       for a, ca, b, cb in joins)
        target = nodes.get(dst.table.casefold(), {})
        unique = (target.get("props") or {}).get("unique_keys", [])
        if not db:
            if not any(tuple(k) == (dst.name.casefold(),) for k in unique):
                notes.append({"rule": "possible_fanout", "message":
                              f"The indexed keys do not prove {pair[1]}.{dst.name} is unique."})
            continue
        key = quote(dst.name)
        if not db.select(f"SELECT {key} FROM {quote(pair[1])} WHERE {key} IS NOT NULL "
                         f"GROUP BY {key} HAVING COUNT(*) > 1 LIMIT 1").rows:
            continue
        notes.append({"rule": "fanout", "message":
                      f"The sample has multiple rows per {pair[1]}.{dst.name}. "
                      f"This {'declared' if declared else 'undeclared'} join key can repeat each input row."})
        # A redundant join to another copy of the same relation on the same non-null key cannot filter rows.
        used = any(c.table.casefold() == dst.table.casefold() and c.find_ancestor(exp.Join) is not j
                   for c in tree.find_all(exp.Column))
        has_star = any(isinstance(e, exp.Star) or isinstance(e, exp.Column) and e.is_star for e in tree.expressions)
        if pair[0] == pair[1] and src.name.casefold() == dst.name.casefold() and not used and not has_star \
                and not db.select(f"SELECT 1 FROM {quote(pair[1])} WHERE {key} IS NULL LIMIT 1").rows:
            j.pop()
            notes.append({"rule": "redundant_join", "message": "Remove the unused second copy of the same relation."})


def run_checked(svc, system: str, sql: str) -> dict:
    try:
        checked = svc.validate_query(sql, system)
        result = svc.db(system).select(checked, max_rows=20)
        return {"sql": checked, "rows": result.rows, "columns": result.columns,
                "truncated": result.truncated, "status": "verified"}
    except (SandboxError, ValueError) as exc:
        return {"sql": sql, "status": "refused", "reason": str(exc)}


def review(runtime, system: str, sql: str, question: str) -> dict:
    svc = DataAnswerService(runtime.settings, graph=runtime.graph)
    db = svc.db(system) if system in svc.boxes() else None
    out = {"system": system, "original": {"sql": sql}, "corrected": None, "findings": [], "evidence": []}
    notes = out["findings"]
    try:
        tree = statement(sql, db.dialect if db else "tsql")
        objects = {o["name"].casefold(): o for o in db.objects()} if db else {}
        nodes = check_schema(tree, graph_relations(runtime, system), db, objects, out["evidence"])
    except (ValueError, OptimizeError) as exc:
        notes.append({"rule": "schema", "message": str(exc)})
        out["original"].update(status="refused", reason=str(exc))
        return out
    original = tree.sql(dialect="sqlite")
    out["original"] = run_checked(svc, system, original) if db else {"sql": original, "status": "no_sandbox"}
    aliases = {a.casefold(): t.name for a, t in traverse_scope(tree)[-1].sources.items() if isinstance(t, exp.Table)}
    if len(aliases) == len(nodes) or db:
        metric = chosen_metric(runtime, svc if db else None, system, question, aliases, out["evidence"])
        metric_fix(tree, metric, notes)
        if metric is None:
            guide_status_fix(tree, question, aliases, objects, sql_notes(svc.settings, system), notes)
            flag_fix(tree, question, aliases, db, objects, notes)
        counting_guide(tree, question, aliases, svc if db else None, system, notes)
        date_fix(tree, notes)
        unit_fix(tree, question, notes)
        check_joins(tree, aliases, db, notes, svc.joins(system) if db else [], nodes)
    updated = tree.sql(dialect="sqlite")
    if updated != original:
        out["corrected"] = run_checked(svc, system, updated) if db else {"sql": updated, "status": "no_sandbox"}
        a, b = out["original"].get("rows"), out["corrected"].get("rows")
        if a and b and len(a) == len(b) == len(a[0]) == len(b[0]) == 1 and (
                isinstance(a[0][0], (int, float)) and isinstance(b[0][0], (int, float))) and not any(
                n["rule"] == "units" for n in notes):
            out["original_minus_corrected"] = round(a[0][0] - b[0][0], 10)
        elif a is not None and b is not None and not out["original"].get("truncated") and not out["corrected"].get("truncated") \
                and not any(n["rule"] == "units" for n in notes):
            original_rows, corrected_rows = Counter(map(repr, a)), Counter(map(repr, b))
            out["row_difference"] = {"original_only": sum((original_rows - corrected_rows).values()),
                                     "corrected_only": sum((corrected_rows - original_rows).values())}
    if notes:
        out["evidence"].extend(guide_evidence(runtime, system))
    out["evidence"] = list(dict.fromkeys(e for e in out["evidence"] if e))
    return out


def review_reply(result: dict) -> FeatureReply:
    text = ["### SQL review"]
    findings = result["findings"]
    text.extend(f"- {f['message']}" for f in findings)
    if not findings:
        text.append("The available schema and comparison checks found no issue. Business equivalence depends on the intended grain and filters.")
    for label, key in (("Original SELECT", "original"), ("Corrected SELECT", "corrected")):
        if r := result.get(key):
            text.append(f"\n**{label}**\n\n```sql\n{r['sql']}\n```")
            if r.get("status") == "verified":
                text.append(f"Rows: {r['rows']}" + (" (truncated)" if r["truncated"] else ""))
            elif r.get("reason"):
                text.append(f"Query did not run. {r['reason']}")
            else:
                text.append("This system has no built sandbox. The check used the indexed schema.")
    if "original_minus_corrected" in result:
        text.append(f"\nOriginal minus corrected = **{result['original_minus_corrected']:g}**.")
    elif "row_difference" in result:
        diff = result["row_difference"]
        text.append(f"Result rows only in the original: {diff['original_only']}. Only in the corrected: {diff['corrected_only']}.")
    return FeatureReply("\n".join(text), "sql_review", result["evidence"])


def review_chat(runtime, question: str, systems: list[str] | None) -> FeatureReply | None:
    sql = sql_from_question(question)
    if not sql or not _REVIEW.search(question) or not re.match(r"(?is)^\s*(?:SELECT|WITH)\b", sql):
        return None
    if not systems or len(systems) != 1:
        return FeatureReply("Select one system so I can check the query against its SQL schema.", "sql_review")
    return review_reply(review(runtime, systems[0], sql, question))
