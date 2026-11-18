"""Compile a bounded subset of DAX over exact model-to-sandbox bindings."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date
from itertools import count

from sqlglot import exp

from eai.data_answers import DataAnswerService, untraced_numbers
from eai.sandbox import SandboxError

_TOKEN = re.compile(
    r"""\s*(?:(?P<table>'(?:[^']|'')+')|(?P<field>\[[^\]]+\])|(?P<string>"(?:[^"]|"")*")|"""
    r"""(?P<number>\d+(?:\.\d+)?)|(?P<name>[A-Za-z_]\w*)|(?P<op><=|>=|<>|==|&&|\|\||[(),=<>+*\-]))"""
)
_PRECEDENCE = {"||": 1, "&&": 2, "=": 3, "==": 3, "<>": 3, "<": 3, "<=": 3, ">": 3, ">=": 3,
               "+": 4, "-": 4, "*": 5}


class DaxError(ValueError):
    """The available model, context or expression cannot be translated faithfully."""


@dataclass(frozen=True)
class Expr:
    kind: str
    value: str
    args: tuple[Expr, ...] = ()


class Parser:
    def __init__(self, text: str):
        self.tokens = []
        text = text.strip()
        while text:
            match = _TOKEN.match(text)
            if not match:
                raise DaxError(f"Unsupported DAX syntax near {text[:48]!r}.")
            self.tokens.append((match.lastgroup, match[match.lastgroup]))
            if len(self.tokens) > 256:
                raise DaxError("The DAX expression exceeds the translation limit.")
            text = text[match.end():]
        self.index = 0

    def peek(self) -> str:
        return self.tokens[self.index][1] if self.index < len(self.tokens) else ""

    def take(self) -> tuple[str, str]:
        if not self.peek():
            raise DaxError("The DAX expression ends unexpectedly.")
        tok = self.tokens[self.index]
        self.index += 1
        return tok

    def expect(self, value: str) -> None:
        if self.take()[1] != value:
            raise DaxError(f"Expected {value} in DAX.")

    def parse(self, precedence: int = 0, depth: int = 0) -> Expr:
        if depth > 24:
            raise DaxError("The DAX expression is nested too deeply.")
        kind, token = self.take()
        if token == "(":
            left = self.parse(depth=depth + 1)
            self.expect(")")
        elif token == "-":
            left = Expr("negative", "-", (self.parse(6, depth + 1),))
        elif kind == "name" and self.peek() == "(":
            self.take()
            args = []
            if self.peek() != ")":
                args.append(self.parse(depth=depth + 1))
                while self.peek() == ",":
                    self.take()
                    args.append(self.parse(depth=depth + 1))
            self.expect(")")
            left = Expr("call", token.upper(), tuple(args))
        elif kind in {"table", "name"}:
            name = token[1:-1].replace("''", "'") if kind == "table" else token
            if self.peek().startswith("["):
                left = Expr("column", name, (Expr("field", self.take()[1][1:-1]),))
            else:
                left = Expr("table", name)
        elif kind == "field":
            left = Expr("measure", token[1:-1])
        elif kind in {"number", "string"}:
            left = Expr(kind, token if kind == "number" else token[1:-1].replace('""', '"'))
        else:
            raise DaxError(f"Unsupported DAX token {token!r}.")
        while (rank := _PRECEDENCE.get(self.peek(), -1)) >= precedence:
            op = self.take()[1]
            left = Expr("binary", op, (left, self.parse(rank + 1, depth + 1)))
        return left


def parse_dax(text: str) -> Expr:
    parser = Parser(text)
    tree = parser.parse()
    if parser.peek():
        raise DaxError(f"Unsupported DAX syntax near {parser.peek()!r}.")
    return tree


def quote(value: str) -> str:
    return exp.to_identifier(value, quoted=True).sql(dialect="sqlite")


def literal(value: str) -> str:
    return exp.Literal.string(value).sql(dialect="sqlite")


def phrase(value: str) -> str:
    return rf"(?<!\w){re.escape(value)}(?!\w)"


@dataclass(frozen=True)
class Column:
    table: str
    name: str


@dataclass(frozen=True)
class Filter:
    column: Column
    expression: Expr | None = None
    start: str = ""
    end: str = ""
    outer: str = ""


@dataclass(frozen=True)
class Measure:
    id: str
    system: str
    model: str
    name: str
    table: str
    dax: str
    format: str | None
    evidence: str | None


def measures(graph, settings, systems: list[str] | None = None) -> list[Measure]:
    scope = {source: system for system, source_names in settings.systems().items()
             if not systems or system in systems for source in source_names}
    return [
        Measure(nid, scope[n["source"]], p["model"], p["measure"], p["table"], p.get("expression", ""),
                p.get("format"), n.get("passage_id"))
        for nid, n in graph.graph.nodes(data=True)
        if n.get("layer") == "bi" and n.get("kind") == "measure" and n.get("source") in scope
        and (p := n.get("props") or {}).get("measure")
    ]


class Model:
    """Resolve columns and tables through the index, then check the sandbox schema."""

    def __init__(self, service: DataAnswerService, item: Measure):
        self.service = service
        self.item = item
        if item.system not in service.boxes():
            raise DaxError(f"No SQLite sandbox is configured and built for {item.system}.")
        self.db = service.db(item.system)
        self.graph = service.graph.graph
        self.allowed = set(service.settings.systems()[item.system])
        self.tables = {n["name"].casefold(): nid for nid, n in self.graph.nodes(data=True)
                       if n.get("layer") == "bi" and n.get("kind") == "table"
                       and n.get("source") in self.allowed and n.get("props", {}).get("model") == item.model}
        definitions = [m for m in measures(service.graph, service.settings, [item.system]) if m.model == item.model]
        self.measures = {m.name.casefold(): m for m in definitions}
        if len(self.measures) != len(definitions):
            raise DaxError("Measure names in this model are ambiguous.")
        self.objects = {o["name"].casefold(): o for o in self.db.objects()}
        self.aliases = count(1)
        self.expansions = 0
        self._columns: dict[Column, tuple[str, str]] = {}
        self._relations: dict[str, str] = {}
        self.relationships = self._relationships()

    def _relationships(self) -> list[tuple[Column, Column, dict]]:
        result = []
        for src, dst, edge in self.graph.edges(data=True):
            a, b = self.graph.nodes[src], self.graph.nodes[dst]
            ap, bp = a.get("props") or {}, b.get("props") or {}
            if edge["type"] == "relates_to" and a.get("source") in self.allowed and b.get("source") in self.allowed \
                    and ap.get("model") == bp.get("model") == self.item.model:
                result.append((Column(ap["table"], ap["column"]), Column(bp["table"], bp["column"]),
                               edge.get("props") or {}))
        return result

    def outgoing(self, nid: str, kinds: set[str]) -> list[tuple[str, dict]]:
        return [(target, edge) for _, target, edge in self.graph.out_edges(nid, data=True)
                if edge["type"] in kinds]

    def relation(self, table: str) -> str:
        if table.casefold() in self._relations:
            return self._relations[table.casefold()]
        nid = self.tables.get(table.casefold())
        if nid is None:
            raise DaxError(f"Unknown model table {table!r}.")
        p = self.graph.nodes[nid].get("props") or {}
        edges = [(target, edge) for target, edge in self.outgoing(nid, {"reads", "snapshot_of"})
                 if self.graph.nodes[target].get("kind") in {"table", "view"}
                 and self.graph.nodes[target].get("source") in self.allowed
                 and (edge["type"] == "snapshot_of" or edge["confidence"] == "verified")]
        if len(edges) != 1:
            raise DaxError(f"{table} needs exactly one indexed SQL source or snapshot binding.")
        target, edge = edges[0]
        if edge["type"] == "reads" and not p.get("direct_projection"):
            raise DaxError(f"{table} uses a Power Query shape other than a direct SQL projection and static renames.")
        logical = self.graph.nodes[target]["name"]
        parts = logical.split(".")
        names = {self.db.sandbox_name(logical).casefold(), "_".join(parts[-2:]).casefold()} & self.objects.keys()
        if len(names) != 1:
            raise DaxError(f"{logical} has no unique physical relation in the sandbox.")
        name = self.objects[next(iter(names))]["name"]
        self._relations[table.casefold()] = name
        return name

    def column(self, field: Column) -> tuple[str, str]:
        if field in self._columns:
            return self._columns[field]
        relation = self.relation(field.table)
        parent = self.tables[field.table.casefold()]
        nodes = [t for t, _ in self.outgoing(parent, {"contains"})
                 if (self.graph.nodes[t].get("props", {}).get("column") or "").casefold() == field.name.casefold()]
        if len(nodes) != 1:
            raise DaxError(f"Column {field.table}[{field.name}] is missing or ambiguous.")
        props = self.graph.nodes[nodes[0]]["props"]
        if props.get("calculated"):
            raise DaxError(f"Calculated column {field.table}[{field.name}] needs DAX row evaluation.")
        pending = [nodes[0]]
        targets, visited = set(), set()
        while pending:
            nid = pending.pop()
            if nid in visited:
                continue
            visited.add(nid)
            for target, edge in self.outgoing(nid, {"maps_to", "snapshot_of"}):
                nd = self.graph.nodes[target]
                if edge["type"] == "maps_to" and edge["confidence"] != "verified":
                    continue
                if nd.get("kind") == "m_step":
                    pending.append(target)
                elif nd.get("kind") == "column" and nd.get("layer") == "data" and nd.get("source") in self.allowed:
                    logical, _, name = nd["name"].rpartition(".")
                    parts = logical.split(".")
                    physical = {self.db.sandbox_name(logical).casefold(), "_".join(parts[-2:]).casefold()}
                    if relation.casefold() in physical:
                        targets.add(name.casefold())
        cols = [c["name"] for c in self.objects[relation.casefold()]["columns"] if c["name"].casefold() in targets]
        if len(cols) != 1:
            raise DaxError(f"No unique source column for {field.table}[{field.name}] in {relation}.")
        self._columns[field] = (cols[0], (props.get("data_type") or "").casefold())
        return self._columns[field]

    def field(self, field: Column, alias: str) -> str:
        return f"{alias}.{quote(self.column(field)[0])}"

    def relationship_path(self, table: str, incoming: str) -> list[tuple[Column, Column]] | None:
        """Find a unique active lookup path. Reject relationships beyond the compiler's filter semantics."""
        paths = []
        todo = [(table, [], {table.casefold()})]
        while todo:
            here, path, visited = todo.pop()
            if here.casefold() == incoming.casefold():
                paths.append(path)
                if len(paths) > 1:
                    raise DaxError(f"Ambiguous filter paths from {incoming} to {table}.")
                continue
            for a, b, props in self.relationships:
                if not props.get("active"):
                    continue
                both = props.get("cross_filter", "").casefold() in {"bothdirections", "both", "bidirectional"}
                for src, dst in [(a, b), *((b, a),) * both]:
                    if src.table.casefold() == here.casefold() and dst.table.casefold() not in visited:
                        todo.append((dst.table, [*path, (src, dst, props)], visited | {dst.table.casefold()}))
        if not paths:
            return None
        out = []
        for a, b, props in paths[0]:
            if props.get("cross_filter", "").casefold() != "onedirection" \
                    or props.get("from_cardinality", "").casefold() != "many" \
                    or props.get("to_cardinality", "").casefold() != "one":
                raise DaxError("Only active, one-directional many-to-one slicer paths are supported.")
            key = self.field(b, "d")
            sql = f"SELECT {key} FROM {quote(self.relation(b.table))} AS d GROUP BY {key} HAVING COUNT(*) > 1 LIMIT 1"
            if self.db.select(sql).rows:
                raise DaxError(f"The lookup key {b.table}[{b.name}] is not unique in the sandbox.")
            out.append((a, b))
        return out

    def predicate(self, f: Filter, alias: str) -> str:
        key = self.field(f.column, alias)
        if f.outer:
            return f"{key} IS {f.outer}"
        if f.start:
            return f"({key} >= {literal(f.start)} AND {key} < {literal(f.end)})"
        assert f.expression is not None
        return self.boolean(f.expression, f.column, alias)

    def boolean(self, node: Expr, column: Column, alias: str) -> str:
        key = self.field(column, alias)
        if node.kind == "call" and node.value == "ISBLANK" and len(node.args) == 1 \
                and column_key(field_ref(node.args[0])) == column_key(column):
            return f"{key} IS NULL"
        if node.kind != "binary":
            raise DaxError("A CALCULATE filter must be a simple column comparison.")
        a, b = node.args
        if node.value in {"||", "&&"}:
            op = "OR" if node.value == "||" else "AND"
            return f"({self.boolean(a, column, alias)} {op} {self.boolean(b, column, alias)})"
        if column_key(field_ref(a)) != column_key(column) or b.kind not in {"string", "number"} or node.value not in _PRECEDENCE \
                or _PRECEDENCE[node.value] != 3:
            raise DaxError("Only comparisons of a column to a constant are supported in CALCULATE.")
        op = "=" if node.value == "==" else node.value
        if b.kind == "string":
            if op not in {"=", "<>"} or not b.value.isascii():
                raise DaxError("Text filters require ASCII equality or inequality.")
            rhs = literal(b.value)
            blank = "''"
            left = f"{key} COLLATE NOCASE"
        else:
            rhs, blank, left = b.value, "0", key
        if node.value != "==":
            left = f"COALESCE({key}, {blank})" + (" COLLATE NOCASE" if b.kind == "string" else "")
        return f"{left} {op} {rhs}"

    def where(self, table: str, alias: str, filters: tuple[Filter, ...]) -> str:
        parts = []
        for f in filters:
            if f.column.table.casefold() == table.casefold():
                parts.append(self.predicate(f, alias))
                continue
            path = self.relationship_path(table, f.column.table)
            if not path:
                continue  # a disconnected dimension has no filter effect on this table
            if f.outer or (f.expression and any(x.kind == "call" or x.value == "" for x in walk(f.expression))):
                raise DaxError("A relationship filter on DAX's blank member is not supported.")
            aliases = [alias, *(f"p{next(self.aliases)}" for _ in path)]
            predicate = self.predicate(f, aliases[-1])
            for i in range(len(path) - 1, -1, -1):
                a, b = path[i]
                ref = f"{self.field(a, aliases[i])} = {self.field(b, aliases[i + 1])}"
                predicate = (f"EXISTS (SELECT 1 FROM {quote(self.relation(b.table))} AS {aliases[i + 1]} "
                             f"WHERE {ref} AND {predicate})")
            parts.append(predicate)
        return " WHERE " + " AND ".join(f"({p})" for p in parts) if parts else ""

    def emit(self, node: Expr, filters: tuple[Filter, ...], stack: tuple[str, ...]) -> str:
        self.expansions += 1
        if self.expansions > 256:
            raise DaxError("The expanded measure is too large to translate.")
        if len(stack) > 12:
            raise DaxError("The measure dependency chain is too deep.")
        if node.kind == "number":
            return node.value
        if node.kind == "negative":
            return f"(-{self.emit(node.args[0], filters, stack)})"
        if node.kind == "measure":
            name = node.value.casefold()
            if name in stack:
                raise DaxError(f"Circular measure reference [{node.value}].")
            if name not in self.measures:
                raise DaxError(f"Unknown measure [{node.value}].")
            return self.emit(parse_dax(self.measures[name].dax), filters, (*stack, name))
        if node.kind == "binary" and node.value in {"+", "-", "*"}:
            a, b = (self.emit(n, filters, stack) for n in node.args)
            if node.value == "*":
                return f"({a} * {b})"
            return ("(SELECT CASE WHEN x IS NULL AND y IS NULL THEN NULL "
                    f"ELSE COALESCE(x, 0) {node.value} COALESCE(y, 0) END FROM (SELECT {a} AS x, {b} AS y))")
        if node.kind != "call":
            raise DaxError(f"Unsupported DAX expression {node.value!r}.")
        name, args = node.value, node.args
        if name in {"SUM", "AVERAGE", "DISTINCTCOUNT", "COUNTROWS"} and len(args) == 1:
            return self.aggregate(name, args[0], filters)
        if name == "DIVIDE" and len(args) in {2, 3}:
            a, b = (self.emit(n, filters, stack) for n in args[:2])
            if len(args) == 2:
                return f"((1.0 * {a}) / NULLIF({b}, 0))"
            if args[2].kind != "number":
                raise DaxError("DIVIDE needs a numeric constant as its alternate result.")
            return ("(SELECT CASE WHEN y IS NULL OR y = 0 "
                    f"THEN {args[2].value} ELSE (1.0 * x) / y END FROM (SELECT {a} AS x, {b} AS y))")
        if name == "CALCULATE" and len(args) >= 2:
            incoming = [calculate_filter(n) for n in args[1:]]
            keys = {column_key(f.column) for f in incoming}
            return self.emit(args[0], tuple(f for f in filters if column_key(f.column) not in keys) + tuple(incoming), stack)
        if name == "AVERAGEX" and len(args) == 2 and args[0].kind == "call" and args[0].value == "VALUES" \
                and len(args[0].args) == 1 and args[1].kind == "measure":
            field = field_ref(args[0].args[0])
            if field is None:
                raise DaxError("AVERAGEX needs VALUES of one model column.")
            src, values = f"v{next(self.aliases)}", f"g{next(self.aliases)}"
            chosen = self.field(field, src)
            query = f"SELECT DISTINCT {chosen} AS value FROM {quote(self.relation(field.table))} AS {src}"
            context = (*filters, Filter(field, outer=f"{values}.value"))
            return (f"(SELECT AVG({self.emit(args[1], context, stack)}) FROM "
                    f"({query}{self.where(field.table, src, filters)}) AS {values})")
        raise DaxError(f"Unsupported DAX function or argument shape: {name}.")

    def aggregate(self, op: str, expr: Expr, filters: tuple[Filter, ...]) -> str:
        field = field_ref(expr)
        alias = f"t{next(self.aliases)}"
        if op == "COUNTROWS" and expr.kind == "table":
            table, sql = expr.value, "NULLIF(COUNT(*), 0)"
        elif field is not None and op != "COUNTROWS":
            table = field.table
            col = self.field(field, alias)
            dtype = self.column(field)[1]
            if op == "DISTINCTCOUNT":
                group = col + (" COLLATE NOCASE" if dtype == "string" else "")
                sql = f"NULLIF(COUNT(DISTINCT {group}) + MAX(CASE WHEN {col} IS NULL THEN 1 ELSE 0 END), 0)"
            elif dtype not in {"int64", "integer", "decimal", "double", "currency", "float64", "int32"}:
                raise DaxError(f"{op} requires a numeric model column.")
            else:
                sql = f"{'SUM' if op == 'SUM' else 'AVG'}({col})"
        else:
            raise DaxError(f"Unsupported argument for {op}.")
        return f"(SELECT {sql} FROM {quote(self.relation(table))} AS {alias}{self.where(table, alias, filters)})"


def walk(node: Expr):
    yield node
    for child in node.args:
        yield from walk(child)


def field_ref(node: Expr) -> Column | None:
    return Column(node.value, node.args[0].value) if node.kind == "column" else None


def column_key(field: Column | None) -> tuple[str, str] | None:
    return (field.table.casefold(), field.name.casefold()) if field else None


def calculate_filter(node: Expr) -> Filter:
    fields = {f for n in walk(node) if (f := field_ref(n)) is not None}
    if len(fields) != 1:
        raise DaxError("A CALCULATE predicate must reference one model column.")
    return Filter(next(iter(fields)), node)


_MONTHS = {name.casefold(): i for i, name in enumerate(calendar.month_name) if name}
_MONTHS.update({name.casefold(): i for i, name in enumerate(calendar.month_abbr) if name})
_PERIOD = re.compile(
    rf"\b(?:(?P<q>Q[1-4])|(?P<m>{'|'.join(_MONTHS)}))\s+(?P<y>20\d{{2}})\b|"
    r"\b(?P<iso>20\d{2}-\d{2}(?:-\d{2})?)\b|\b(?P<year>20\d{2})\b", re.I,
)


def period(raw: str) -> tuple[str, tuple[str, str] | None]:
    matches = list(_PERIOD.finditer(raw))
    if not matches:
        return raw, None
    if len(matches) != 1:
        raise DaxError("Select a single day, month, quarter or year for this measure.")
    m = matches[0]
    if iso := m["iso"]:
        if len(iso) == 10:
            from datetime import timedelta

            day = date.fromisoformat(iso)
            extent = (iso, (day + timedelta(days=1)).isoformat())
            return _PERIOD.sub(" <slicer> ", raw), extent
        year, start = map(int, iso.split("-"))
        width = 1
    else:
        year = int(m["y"] or m["year"])
        start, width = (1, 12)
        if m["q"]:
            start, width = (int(m["q"][1]) - 1) * 3 + 1, 3
        if m["m"]:
            start, width = _MONTHS[m["m"].casefold()], 1
    end_year, end_month = divmod(start + width - 1, 12)
    extent = date(year, start, 1).isoformat(), date(year + end_year, end_month + 1, 1).isoformat()
    return _PERIOD.sub(" <slicer> ", raw), extent


def slicers(model: Model, question: str, selectors: dict[str, str]) -> tuple[Filter, ...]:
    raw = re.sub(phrase(model.item.name), " ", question, flags=re.I)
    raw = re.sub(phrase(model.item.model) + "|" + phrase(model.item.system), " ", raw, flags=re.I)
    raw, extent = period(raw)
    out = []
    chosen = list(selectors.items())
    fields: dict[str, list[Column]] = {}
    candidate_columns = {"region_name", "order_status", "invoice_status", "segment", "pet_type",
                         "date_key", "visit_month", "order_day"}
    for table_nid in model.tables.values():
        for nid, _ in model.outgoing(table_nid, {"contains"}):
            p = model.graph.nodes[nid].get("props") or {}
            name = p.get("column", "")
            if name.casefold() in candidate_columns:
                fields.setdefault(name.casefold(), []).append(Column(p["table"], name))
    for key, value in chosen:
        table, sep, column = key.rpartition(".")
        if not sep:
            raise DaxError("Structured slicers must use model table.column names.")
        f = Column(table, column)
        _, dtype = model.column(f)
        term = "string"
        if dtype in {"int64", "integer", "decimal", "double", "currency", "float64", "int32"}:
            if not re.fullmatch(r"-?\d+(?:\.\d+)?", value):
                raise DaxError(f"{table}[{column}] needs a numeric slicer value.")
            term = "number"
        out.append(calculate_filter(Expr("binary", "=", (Expr("column", table, (Expr("field", column),)),
                                                         Expr(term, value)))))
    if extent:
        dates = fields.get("date_key", [])
        lookup = [b for _, b, p in model.relationships if p.get("active") and b in dates]
        if lookup:
            dates = list(dict.fromkeys(lookup))
        if not dates:
            dates = fields.get("visit_month", []) + fields.get("order_day", [])
        if len(dates) != 1:
            raise DaxError("The model has no unambiguous date slicer.")
        if dates[0].name == "visit_month" and re.search(r"\b20\d{2}-\d{2}-\d{2}\b", question):
            raise DaxError("The visit model is grouped by month and cannot slice individual days.")
        out.append(Filter(dates[0], start=extent[0], end=extent[1]))
    for field_name in ("region_name", "order_status", "invoice_status", "segment", "pet_type"):
        if not raw.strip():
            break
        for f in fields.get(field_name, []):
            col, _ = model.column(f)
            values = sorted((r[0] for r in model.db.filter_values(model.relation(f.table), col, col)
                             if isinstance(r[0], str)), key=len, reverse=True)
            matched = [v for v in values if re.search(phrase(v), raw, re.I)]
            if len(matched) > 1:
                raise DaxError(f"Multiple values for {field_name} need an explicit model slicer.")
            if matched:
                value = matched[0]
                raw = re.sub(phrase(value), " <slicer> ", raw, flags=re.I)
                out.append(calculate_filter(Expr("binary", "=", (
                    Expr("column", f.table, (Expr("field", f.name),)), Expr("string", value),
                ))))
    raw = re.sub(r"\b(?:for|in|during|by|where)\s+(?:the\s+)?<slicer>(?:\s+(?:region|segment|status|month|quarter))?",
                 " ", raw, flags=re.I)
    raw = raw.replace("<slicer>", " ")
    if re.search(r"\b(for|during|where|by|in|from|with)\s+[A-Za-z0-9]", raw, re.I):
        raw = re.sub(r"\b(?:for (?:the )?(?:full (?:snapshot|sample)|all (?:rows|time))|"
                     r"in (?:the )?(?:sample|snapshot)|with (?:its |the )?(?:dax|sql|results?)|"
                     r"in sql|from power bi)\b",
                     " ", raw, flags=re.I)
        raw = re.sub(r"\b(?:for|during|where|by|in|from|with)\s+(?=(?:show|give|return|compute)\b)", " ", raw, flags=re.I)
        if re.search(r"\b(for|during|where|by|in|from|with)\s+[A-Za-z0-9]", raw, re.I):
            raise DaxError("A requested slicer could not be resolved. Select a model column and a single value.")
    return tuple(out)


def compute(service: DataAnswerService, item: Measure, question: str = "", filters: dict | None = None,
            *, plan: Model | None = None) -> dict:
    """Execute a translated scalar SELECT and trace any displayed numeric value to its row."""
    payload = {"status": "refused", "model": item.model, "measure": item.name, "dax": item.dax,
               "evidence": item.evidence, "system": item.system}
    try:
        model = plan or Model(service, item)
        context = slicers(model, question, filters or {})
        sql = f"SELECT {model.emit(parse_dax(item.dax), context, (item.name.casefold(),))} AS measure_value"
        checked = service.validate_query(sql, item.system)
        result = model.db.select(checked, max_rows=1)
        value = result.rows[0][0]
        shown = "BLANK" if value is None else (
            f"{value:.6%}" if "%" in (item.format or "") else format(value, ".12g")
        )
        # Trace the raw scalar. Percent formatting is a deterministic presentation of the same row.
        if value is not None and untraced_numbers(str(value), "", result.rows):
            raise DaxError("The displayed value could not be traced to the SQL result.")
        payload.update(status="verified", sql=checked, rows=result.rows, columns=result.columns,
                       value=value, display=shown, filters=[f"{f.column.table}[{f.column.name}]" for f in context])
    except (DaxError, SandboxError, ValueError, RecursionError) as exc:
        payload["reason"] = str(exc)
    return payload



_MEASURE_REQUEST = re.compile(r"\b(?:calculate|compute|evaluate|run|execute|what(?:'s| is| was)|give me|how (?:much|many))\b", re.I)
_MEASURE_DETAIL = re.compile(r"\b(?:how (?:is|does)|define|definition|why|which|what does|show me (?:the )?dax)\b", re.I)
_INTERROGATIVE = re.compile(r"\b(?:how (?:much|many)|what(?:['’]s| is| are| was| were))\b", re.I)


def find_measure(items: list[Measure], text: str) -> list[Measure]:
    by_model = [m for m in items if re.search(phrase(m.model), text, re.I)]
    hits = [m for m in by_model or items if re.search(phrase(m.name), text, re.I)]
    width = max((len(m.name) for m in hits), default=0)
    return [m for m in hits if len(m.name) == width]


def measure_chat(runtime, question: str, systems: list[str] | None):
    from eai.answer.feature_reply import FeatureReply
    from eai.answer.modes import is_definition

    if is_definition(question) or not _MEASURE_REQUEST.search(question) or _MEASURE_DETAIL.search(question):
        return None
    explicit = bool(re.search(r"\b(?:dax|measure|power\s*bi)\b", question, re.I))
    if not explicit and len(_INTERROGATIVE.findall(question)) > 1:
        return None
    items = measures(runtime.graph, runtime.settings, systems)
    found = find_measure(items, question)
    if not explicit and not (found and len(found[0].name.split()) >= 2 and
                             re.search(r"\b(?:calculate|compute|what(?:'s| is| was))\b", question, re.I)):
        return None
    if not found:
        return FeatureReply("I could not find a named DAX measure in the selected system. Include its exact name and model.",
                            "powerbi_measure") if explicit and re.search(r"\bmeasure\b", question, re.I) else None
    if len(found) != 1:
        return FeatureReply("The measure name matches more than one model. Include the model name.", "powerbi_measure")
    remaining = re.sub(phrase(found[0].name), " ", question, flags=re.I)
    if find_measure(items, remaining):
        if explicit:
            return FeatureReply("Ask for one Power BI measure at a time to see its checked result and SQL.",
                                "powerbi_measure")
        return None
    service = DataAnswerService(runtime.settings, graph=runtime.graph)
    result = compute(service, found[0], question)
    return measure_reply(result)


def measure_reply(result: dict):
    from eai.answer.feature_reply import FeatureReply

    heading = f"**{result['model']} Â· {result['measure']}**"
    if result["status"] == "refused":
        text = f"{heading}\n\nCannot compute this measure. {result['reason']}\n\n```dax\n{result['dax']}\n```"
        return FeatureReply(text, "powerbi_measure", [result["evidence"]])
    text = (f"{heading} = **{result['display']}**\n\n"
            f"**DAX**\n\n```dax\n{result['dax']}\n```\n\n"
            f"**Checked read-only SQL**\n\n```sql\n{result['sql']}\n```\n\n"
            f"| measure_value |\n|---:|\n| {result['display']} |")
    return FeatureReply(text, "powerbi_measure", [result["evidence"]], {
        **result, "truncated": False, "untraced": [], "checked_filters": result["filters"],
        "how": "dax", "seconds": 0,
    })
