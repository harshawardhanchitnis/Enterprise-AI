"""Review proposed column changes without executing DDL."""

from __future__ import annotations

import re
from collections import defaultdict

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import traverse_scope

from eai.answer.feature_reply import FeatureReply
from eai.connectors.sql import split_statements, static_view_definition
from eai.connectors.tsql import scan
from eai.sql_review import sql_from_question

_IDENT = r'(?:\[[^\]]+\]|"[^"]+"|[A-Za-z_]\w*)'
_DOTTED = re.compile(rf'{_IDENT}(?:\s*\.\s*{_IDENT}){{1,3}}')
_CHANGE = re.compile(r"\b(?:rename|drop|change|remove|alter)\b", re.I)
_IMPACT = re.compile(r"\b(?:breaks?|impact|affects?|dependen\w*|proposed change)\b", re.I)


def parts(text: str) -> tuple[str, ...]:
    return tuple(s.strip('[]"').casefold() for s in re.findall(_IDENT, text))


def resolve(runtime, name: tuple[str, ...], kinds: set[str], systems: list[str] | None) -> list[tuple[str, dict]]:
    scope = runtime.settings.sources_for(systems)
    direct, suffix = [], []
    for nid, n in runtime.graph.graph.nodes(data=True):
        if n.get("layer") != "data" or n.get("kind") not in kinds or (scope and n.get("source") not in scope):
            continue
        described = tuple(s.casefold() for s in n["name"].split("."))
        if described == name:
            direct.append((nid, n))
        elif described[-len(name):] == name:
            suffix.append((nid, n))
    return direct or suffix


def pick(runtime, name: tuple[str, ...], kinds: set[str], systems: list[str] | None) -> tuple[str, dict]:
    found = resolve(runtime, name, kinds, systems)
    if len(found) != 1:
        detail = "; ".join(n["name"] for _, n in found[:5])
        raise ValueError(f"Select a unique indexed {' or '.join(sorted(kinds))} for {'.'.join(name)}."
                         + (f" Matches: {detail}." if detail else " No matching definition was indexed."))
    return found[0]


def parse_ddl(text: str) -> exp.Expression:
    for dialect in ("tsql", "postgres", "sqlite"):
        try:
            rows = [r for r in sqlglot.parse(text, read=dialect) if r is not None]
            if len(rows) == 1 and isinstance(rows[0], (exp.Alter, exp.Create)):
                return rows[0]
        except SqlglotError:
            continue
    raise ValueError("Paste one complete ALTER TABLE or CREATE OR ALTER VIEW definition.")


def proposed_text(proposal: str) -> str:
    """Take the after side of a unified diff when it contains a full definition."""
    lines = proposal.splitlines()
    if not any(line.startswith(("@@", "diff ")) for line in lines):
        return proposal
    return "\n".join(line[1:] if line.startswith(("+", " ")) else line for line in lines
                     if not line.startswith(("diff ", "index ", "@@", "+++", "---", "-")))


def projection(tree: exp.Expression) -> tuple[dict[str, str], str, list[str]]:
    query = tree.expression
    if not isinstance(query, exp.Select):
        raise ValueError("The view change needs a SELECT with explicitly named output columns.")
    names, order = {}, []
    for col in query.expressions:
        name = col.output_name.casefold()
        if not name or name == "*" or name in names:
            raise ValueError("A star, unnamed output or duplicate output prevents an exact view diff.")
        order.append(name)
        names[name] = col.sql(normalize=True)
    body = query.copy()
    body.set("expressions", [])
    return names, body.sql(normalize=True), order


def column_changes(runtime, ddl: str, systems: list[str] | None) -> tuple[list[tuple[str, dict]], list[str]]:
    tree = parse_ddl(proposed_text(ddl))
    rel = tree.this
    if not isinstance(rel, exp.Table):
        raise ValueError("The change must identify one table or view.")
    name = tuple(p.name.casefold() for p in rel.parts)
    if isinstance(tree, exp.Alter) and str(tree.args.get("kind")).upper() == "TABLE":
        columns = []
        for action in tree.args.get("actions") or []:
            if isinstance(action, exp.RenameColumn):
                columns.append(action.this.name)
            elif isinstance(action, exp.Drop) and str(action.args.get("kind")).upper() == "COLUMN":
                removed = action.args.get("tables") or ([action.this] if action.this else [])
                columns.extend(c.name for c in removed)
        if not columns:
            raise ValueError("The ALTER TABLE must rename or drop a column for this check.")
        return [pick(runtime, (*name, c.casefold()), {"column"}, systems) for c in columns], []
    if not isinstance(tree, exp.Create) or str(tree.args.get("kind")).upper() != "VIEW":
        raise ValueError("The proposed statement must be a table column rename/drop or a view definition.")
    _, view = pick(runtime, name, {"view"}, systems)
    p = runtime.store.by_id.get(view.get("passage_id"))
    if not p:
        raise ValueError("The current view definition is unavailable.")
    raw = p.text.split("\n\n", 1)[-1]
    original = parse_ddl(static_view_definition(raw))
    old, old_scope, old_order = projection(original)
    new, new_scope, new_order = projection(tree)
    affected = list(old) if old_scope != new_scope or old_order != [n for n in new_order if n in old] \
        else [n for n, sql in old.items() if new.get(n) != sql]
    targets = [pick(runtime, (*tuple(view["name"].lower().split(".")), n), {"column"}, systems) for n in affected]
    warnings = [f"New output {n} had no existing column dependents." for n in new if n not in old]
    return targets, warnings


def item_location(runtime, item: dict) -> dict:
    graph_node = runtime.graph.graph.nodes[item["id"]]
    evidence = item.get("passage_id") or next((v["evidence"] for v in reversed(item.get("via", []))
                                                if v.get("evidence")), None)
    p = runtime.store.by_id.get(evidence)
    props = graph_node.get("props") or {}
    return {"id": item["id"], "name": item["name"], "kind": item["kind"], "confidence": item.get("confidence", "verified"),
            "file": item.get("path") or (p.path if p else None), "source": graph_node.get("source"),
            "line": props.get("line") or (p.start_line if p and p.start_line > 0 else None),
            "evidence": evidence, "via": item.get("via", [])}


def parsed_statement_reference(sql: str, relation: tuple[str, ...], column: str) -> bool:
    """Confirm qualified refs, or an unqualified field with exactly one possible relation."""
    body = re.sub(r"(?is)^\s*(?:CREATE|ALTER).*?\bAS\s+(?:BEGIN\s+)?", "", sql, count=1)
    body = re.sub(r"(?is)^\s*BEGIN\s+", "", body, count=1)
    try:
        tree = sqlglot.parse_one(body, read="tsql")
    except SqlglotError:
        return False
    for scope in traverse_scope(tree):
        aliases = {a.casefold(): tuple(p.name.casefold() for p in v.parts)
                   for a, v in scope.sources.items() if isinstance(v, exp.Table)}
        for c in scope.columns:
            key = c.table.casefold() if c.table else next(iter(aliases)) if len(aliases) == len(scope.sources) == 1 else ""
            candidate = aliases.get(key, ())
            if c.name.casefold() != column or not candidate:
                continue
            keep = min(len(candidate), len(relation))
            if candidate[-keep:] == relation[-keep:]:
                return True
    return False


def statements(runtime, item: dict, target: dict) -> list[dict]:
    if item["kind"] not in {"procedure", "function", "trigger"}:
        return []
    p = runtime.store.by_id.get(item["evidence"])
    if p is None:
        return []
    sql = p.text.split("\n\n", 1)[-1]
    table, _, column = target["name"].rpartition(".")
    short = table.split(".")[-1]
    found = []
    for chunk, lo, hi in split_statements(sql, dialect="tsql", keep_modules=False):
        sc = scan(chunk)
        reads = sc.reads | sc.writes | (sc.dynamic.reads | sc.dynamic.writes if sc.dynamic else set())
        related = any(n.split(".")[-1] == short for n in reads)
        named = column in sc.names or bool(sc.dynamic and column in sc.dynamic.names)
        if related and (named or sc.star_tables):
            lines = chunk.splitlines()
            hit = next((i for i, line in enumerate(lines)
                        if re.search(rf'(?<!\w){re.escape(column)}(?!\w)', line, re.I)), 0)
            start = max(1, p.start_line + lo - 1)
            found.append({**item, "kind": "procedure_statement",
                          "name": f"{item['name']} (statement at lines {start}–{max(start, p.start_line + hi - 1)})",
                          "line": start + hit, "confidence": "verified"
                          if parsed_statement_reference(chunk, tuple(table.split(".")), column) else "possible"})
    return found


def impacts(runtime, target: tuple[str, dict], systems: list[str] | None) -> dict:
    nid, node = target
    items = runtime.graph.impact(nid, 12, data_lineage=False)
    scope = runtime.settings.sources_for(systems)
    g = runtime.graph.graph
    ids = {a["id"] for a in items}
    for it in list(items):
        if it["kind"] != "visual":
            continue
        for pg, _, edge in g.in_edges(it["id"], data=True):
            if edge["type"] != "contains" or g.nodes[pg]["kind"] != "page":
                continue
            if pg not in ids:
                ids.add(pg)
                items.append({"id": pg, **g.nodes[pg], "confidence": it["confidence"], "via": it["via"]})
            else:
                previous = next(a for a in items if a["id"] == pg)
                if it["confidence"] == "verified":
                    previous["confidence"] = "verified"
            for rpt, _, parent in g.in_edges(pg, data=True):
                if parent["type"] == "contains" and g.nodes[rpt]["kind"] == "report" and rpt not in ids:
                    ids.add(rpt)
                    items.append({"id": rpt, **g.nodes[rpt], "confidence": it["confidence"], "via": it["via"]})
    locations = [item_location(runtime, item) for item in items if not scope or g.nodes[item["id"]]["source"] in scope]
    locations = documented_dependents(locations, node["name"])
    detail = [st for item in locations for st in statements(runtime, item, node)]
    return {"column": node["name"], "evidence": node.get("passage_id"), "items": [*locations, *detail]}


def _tail(name: str, n: int) -> str:
    return ".".join(name.casefold().split(".")[-n:])


def documented_dependents(items: list[dict], column: str) -> list[dict]:
    """Keep a dictionary entry only when it documents something that depends on the column.

    The graph reaches dictionary entries through the relation they describe, so every measure documented for a
    view would otherwise be listed, including measures that never read the changed column."""
    relation = column.rsplit(".", 1)[0]
    relations = {_tail(relation, 2)} | {_tail(i["name"], 2) for i in items if i["kind"] in {"view", "table"}}
    measures = {m[1].casefold() for i in items if i["kind"] == "measure"
                for m in [re.search(r"\[([^\]]+)\]\s*$", i["name"])] if m}
    kept = []
    for item in items:
        if item["kind"] == "metric_dictionary":
            m = re.search(r"\[([^\]]+)\]\s*$", item["name"])
            if not m or m[1].casefold() not in measures:
                continue
        elif item["kind"] == "asset_dictionary" and _tail(item["name"], 2) not in relations:
            continue
        kept.append(item)
    return kept


def check(runtime, text: str, systems: list[str] | None) -> dict:
    warnings = []
    try:
        sql = sql_from_question(text)
        marker = re.search(r"(?im)^[ \t]*(?:ALTER TABLE|CREATE(?: OR ALTER)? VIEW)\b", text)
        if sql and re.search(r"(?im)^\s*(?:[+ ]\s*)?(?:ALTER TABLE|CREATE(?: OR ALTER)? VIEW)\b", sql):
            ddl = sql
        elif marker and not text.startswith(("diff ", "@@")):
            ddl = text[marker.start():]
        else:
            ddl = text
        if re.search(r"(?im)^\s*(?:[+ ]\s*)?(?:ALTER TABLE|CREATE(?: OR ALTER)? VIEW)\b", ddl):
            targets, warnings = column_changes(runtime, ddl, systems)
            warnings.insert(0, "The DDL proposal was inspected as text only.")
        else:
            found = [m.group() for m in _DOTTED.finditer(text)]
            if not found:
                raise ValueError("Use a qualified column name or paste a supported SQL change.")
            targets = [pick(runtime, parts(found[0]), {"column"}, systems)]
        return {"changes": [impacts(runtime, t, systems) for t in targets], "messages": warnings}
    except (SqlglotError, ValueError, KeyError) as exc:
        return {"changes": [], "messages": [str(exc)]}


def impact_reply(result: dict) -> FeatureReply:
    text = ["### Column change impact"]
    evidence: dict[str, str] = {}

    def cite(pid) -> str:
        return " [" + evidence.setdefault(pid, f"S{len(evidence) + 1}") + "]" if pid else ""

    text.extend(result["messages"])
    for c in result["changes"]:
        text.append(f"\n**{c['column']}**{cite(c['evidence'])}")
        if not c["items"]:
            text.append("The indexed graph has no dependent for this column.")
        groups = defaultdict(list)
        for item in c["items"]:
            groups[item["kind"]].append(item)
        for kind, items in groups.items():
            text.append(f"\n**{kind.replace('_', ' ').capitalize()}**")
            for item in items:
                label = "confirmed" if item["confidence"] == "verified" else "possible"
                file = item["file"]
                loc = f" · `{file}{':' + str(item['line']) if item['line'] else ''}`" if file else ""
                text.append(f"- {item['name']} ({label}){loc}{cite(item['evidence'])}")
    return FeatureReply("\n".join(text), "column_impact", list(evidence))


def impact_chat(runtime, question: str, systems: list[str] | None) -> FeatureReply | None:
    ddl = re.search(r"\b(?:ALTER TABLE|CREATE OR ALTER VIEW)\b", question, re.I)
    candidate = _DOTTED.search(question)
    if not ddl:
        if not (_CHANGE.search(question) and _IMPACT.search(question) and candidate):
            return None
        name = parts(candidate.group())
        if not resolve(runtime, name, {"column"}, systems) and resolve(runtime, name, {"table", "view"}, systems):
            return None
    return impact_reply(check(runtime, question, systems))
