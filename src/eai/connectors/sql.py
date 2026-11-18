"""SQL connector built on sqlglot (a real SQL parser, with dialect support).

Splits a script into statements while keeping exact line numbers, then for each statement produces:
  * CREATE TABLE  -> table and column nodes, foreign-key ``references`` edges;
  * CREATE VIEW   -> view node, ``reads`` edges to tables and, where resolvable, to columns;
  * CREATE PROCEDURE/FUNCTION -> routine node with ``reads``, ``writes`` and ``calls`` edges;
  * INSERT/UPDATE/DELETE/MERGE/SELECT scripts -> script node with ``reads``/``writes`` edges.
Every statement that defines something also becomes a citable passage.

T-SQL specifics: a batch ends at a GO line, and a procedure, function, trigger or view runs to the end
of its batch (its body contains ';'). Procedure bodies are read with the token scan in ``tsql.py``,
because sqlglot does not parse them. Descriptions written with sp_addextendedproperty (as SQL Server
Data Tools projects do) are added to the passage of the object they describe.

Identifiers are normalised to lower case. With a ``database`` configured for the source, names are
qualified as database.schema.name (T-SQL defaults the schema to dbo), so two databases with the same
schema names, such as an OLTP database and its data warehouse, do not collide.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict

import sqlglot
from sqlglot import exp
from sqlglot.lineage import lineage

from eai.connectors.base import FileContext, classpath_path, input_file, node_id, passage_id
from eai.connectors.tsql import lex, module_header, qualify, scan, strip_leading_comments
from eai.models import ConnectorResult, Edge, Node, Passage

logging.getLogger("sqlglot").setLevel(logging.ERROR)  # "falling back to Command" warnings for T-SQL extras

_DOLLAR = re.compile(r"\$[A-Za-z_]*\$")
_GO_LINE = re.compile(r"[ \t]*GO[ \t]*(?:\r?\n|$)", re.IGNORECASE)
_STATIC_EXEC = re.compile(r"EXEC(?:UTE)?\s+(?:\[?sys\]?\.)?\[?sp_executesql\]?\s+N?'((?:[^']|'')*)'\s*;?",
                          re.IGNORECASE)


def static_view_definition(sql: str) -> str:
    """Recognize one literal CREATE VIEW wrapped in EXEC sp_executesql. Never evaluate SQL strings."""
    match = _STATIC_EXEC.fullmatch(strip_leading_comments(sql).strip())
    if match:
        body = match[1].replace("''", "'")
        header = module_header(body)
        if header and header[0] == "view":
            return body
    return sql


def _spans(text: str, lo: int, hi: int, dialect: str, semicolons: bool, gos: bool) -> list[tuple[int, int]]:
    """Character spans of statements in text[lo:hi], split outside strings and comments."""
    out: list[tuple[int, int]] = []
    i, start = lo, lo
    quote: str | None = None
    while i < hi:
        if quote:
            if text.startswith(quote, i):
                if quote == "'" and text.startswith("''", i):
                    i += 2
                    continue
                i += len(quote)
                quote = None
            else:
                i += 1
            continue
        if gos and (i == lo or text[i - 1] == "\n"):
            m = _GO_LINE.match(text, i)
            if m:
                out.append((start, i))
                i = start = min(m.end(), hi)
                continue
        ch = text[i]
        if text.startswith("--", i):
            j = text.find("\n", i)
            i = hi if j == -1 or j > hi else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = hi if j == -1 or j > hi else j + 2
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch == "[" and dialect == "tsql":
            quote = "]"
        elif ch == "$" and dialect != "tsql":
            m = _DOLLAR.match(text, i)
            if m:
                quote = m.group(0)
                i = m.end()
                continue
        elif ch == ";" and semicolons:
            out.append((start, i))
            start = i + 1
        i += 1
    out.append((start, hi))
    return out


def split_statements(text: str, dialect: str = "postgres", *, keep_modules: bool = True) -> list[tuple[str, int, int]]:
    """Split a script into statements. Returns (sql, start_line, end_line).

    Postgres and others: on ';' outside strings, comments and $$ bodies.
    T-SQL: into batches on GO lines; a CREATE PROCEDURE/FUNCTION/TRIGGER/VIEW batch stays whole,
    other batches split further on ';'.
    """
    if dialect == "tsql":
        spans: list[tuple[int, int]] = []
        for lo, hi in _spans(text, 0, len(text), dialect, semicolons=False, gos=True):
            if keep_modules and module_header(text[lo:hi]):
                spans.append((lo, hi))
            else:
                spans.extend(_spans(text, lo, hi, dialect, semicolons=True, gos=False))
    else:
        spans = _spans(text, 0, len(text), dialect, semicolons=True, gos=False)
    out: list[tuple[str, int, int]] = []
    for lo, hi in spans:
        chunk = text[lo:hi]
        stripped = chunk.strip()
        if not stripped or not _has_code(stripped):
            continue
        first = lo + (len(chunk) - len(chunk.lstrip()))
        last = lo + len(chunk.rstrip()) - 1
        out.append((stripped, text.count("\n", 0, first) + 1, text.count("\n", 0, last) + 1))
    return out


def _has_code(sql: str) -> bool:
    no_comments = re.sub(r"/\*.*?\*/", "", sql, flags=re.DOTALL)
    no_comments = re.sub(r"--[^\n]*", "", no_comments)
    return bool(no_comments.strip())


def table_name(t: exp.Table) -> str:
    return ".".join(p for p in (t.catalog, t.db, t.name) if p).lower()


def projected_columns(query: exp.Expression, dialect: str, database: str | None) -> dict[str, set[str]]:
    """Projection names and the database-column IDs their expressions depend on."""
    if not isinstance(query, exp.Query):
        return {}
    out = {}
    for projection in query.selects:
        name = projection.alias_or_name
        if not name or projection.is_star:
            continue
        refs = set()
        try:
            leaves = lineage(name, query, schema={}, dialect=dialect).walk()
            for leaf in leaves:
                if isinstance(leaf.expression, exp.Table):
                    column = leaf.name.rsplit(".", 1)[-1].strip('[]"').lower()
                    relation = qualify(table_name(leaf.expression), database, dialect)
                    refs.add(node_id("data", "column", f"{relation}.{column}"))
        except sqlglot.errors.SqlglotError:
            continue
        if refs:
            out[name] = refs
    return out


def written_name(t: exp.Table) -> str:
    """The name as the source writes it, case kept: Warehouse.StockItemHoldings."""
    return ".".join(p for p in (t.catalog, t.db, t.name) if p)


def _title(kind: str, written: str | None, name: str) -> str:
    """Passage title. IDs are lower case (stockitemholdings); the written form (StockItemHoldings) is shown
    too when it differs, so search and the router can see the words inside a name."""
    if written and written.lower() != name:
        return f"SQL {kind} {written} ({name})"
    if written and written != name and written.lower() == name:
        return f"SQL {kind} {written}"
    return f"SQL {kind} {name}"


# --------------------------------------------------------------------------- T-SQL CREATE TABLE

_CREATE_TABLE = re.compile(r"\s*CREATE\s+TABLE\b", re.IGNORECASE)
_CREATE_INDEX = re.compile(r"CREATE\s+(UNIQUE\s+)?(?:CLUSTERED\s+|NONCLUSTERED\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?"
                           r"([\w\[\]\".]+)\s+ON\s+([\w\[\]\".]+)\s*\((.*)\)", re.IGNORECASE | re.DOTALL)


def table_name_text(written: str) -> str:
    """A table name as written in DDL text ("[Sales].[Invoices]", "pets"), without quoting."""
    return ".".join(part.strip('[]"') for part in written.split("."))
_HISTORY_TABLE = re.compile(r"HISTORY_TABLE\s*=\s*(\[[^\]]+\]|\w+)\s*\.\s*(\[[^\]]+\]|\w+)", re.IGNORECASE)
_TSQL_TABLE_EXTRAS = [
    # dynamic data masking: MASKED WITH (FUNCTION = 'default()')
    (re.compile(r"\bMASKED\s+WITH\s*\(\s*FUNCTION\s*=\s*'[^']*'\s*\)", re.IGNORECASE), ""),
    # partition scheme on a constraint or the table: ON [PS_Date] ([Date Key])
    (re.compile(r"\bON\s+\[?[A-Za-z_]\w*\]?\s*\(\s*\[?[^()\[\]]+\]?\s*\)", re.IGNORECASE), ""),
    # memory-optimized hash keys: NONCLUSTERED HASH (...) WITH (BUCKET_COUNT = n)
    (re.compile(r"\bHASH\b(?=\s*\()", re.IGNORECASE), ""),
    (re.compile(r"\bWITH\s*\(\s*BUCKET_COUNT\s*=\s*\d+\s*\)", re.IGNORECASE), ""),
    # inline index definitions: INDEX name [UNIQUE] [CLUSTERED|NONCLUSTERED] [COLUMNSTORE] [(cols)]
    (re.compile(r",\s*INDEX\s+\[?\w+\]?\s+(?:UNIQUE\s+)?(?:(?:NON)?CLUSTERED\s+)?(?:COLUMNSTORE\s*)?(?:\([^()]*\))?",
                re.IGNORECASE), ""),
]


def parse_tsql_create(sql: str) -> exp.Expression:
    """Parse a T-SQL CREATE TABLE, first as written, then without the storage options sqlglot
    does not read (masking, partition schemes, hash buckets, inline indexes). Columns, keys and
    foreign keys are what the graph needs, and those are kept."""
    try:
        return sqlglot.parse_one(sql, read="tsql")
    except Exception:
        cleaned = sql
        for pattern, repl in _TSQL_TABLE_EXTRAS:
            cleaned = pattern.sub(repl, cleaned)
        return sqlglot.parse_one(cleaned, read="tsql")


# --------------------------------------------------------------------------- extended properties

_DESC_NAMES = {"description", "ms_description"}
_POSITIONAL = ["@name", "@value", "@level0type", "@level0name", "@level1type", "@level1name",
               "@level2type", "@level2name"]


def extended_property(sql: str) -> dict[str, str] | None:
    """Arguments of an sp_addextendedproperty call, or None."""
    if "sp_addextendedproperty" not in sql.lower():
        return None
    toks = lex(sql)
    start = next((i for i, t in enumerate(toks) if t.text.lower() == "sp_addextendedproperty"), None)
    if start is None:
        return None
    args: dict[str, str] = {}
    i, pos = start + 1, 0
    while i < len(toks):
        t = toks[i]
        if t.text.startswith("@") and i + 2 < len(toks) and toks[i + 1].text == "=":
            args[t.text.lower()] = toks[i + 2].text
            i += 3
        elif t.kind in ("string", "word", "ident") and pos < len(_POSITIONAL):
            args[_POSITIONAL[pos]] = t.text
            pos += 1
            i += 1
        else:
            i += 1
    return args


# BULK INSERT schema.table FROM 'C:\...\file.csv' (T-SQL also accepts the path in double quotes)
_BULK_INSERT = re.compile(r"""\bBULK\s+INSERT\s+(\S+)\s+FROM\s+['"]([^'"]+)['"]""", re.I)
# Where a loading statement starts inside a routine's body (BULK INSERT first, so it is not read as INSERT).
_LOAD_START = re.compile(r"\b(?:BULK\s+INSERT|(?<!BULK )INSERT\s+INTO|MERGE\s+(?:INTO\s+)?(?=[\w\[])|TRUNCATE\s+TABLE)\b",
                         re.I)


def statement_sources(sql: str, q=lambda n: n) -> dict[str, list[str]]:
    """For a routine with several loading statements: written table -> the tables and files that statement
    reads. silver.load_silver fills six tables, each from one bronze table; without this, every table it
    writes would seem to come from everything it reads. Empty when the routine has fewer than two loading
    statements, or when a statement's own reads and writes cannot be told apart."""
    starts = [m.start() for m in _LOAD_START.finditer(sql)]
    if len(starts) < 2:
        return {}
    out: dict[str, set[str]] = {}
    for a, b in zip(starts, [*starts[1:], len(sql)], strict=True):
        part = sql[a:b]
        found = scan(part)
        files = {input_file(m.group(2))[1] for m in _BULK_INSERT.finditer(part)}
        for t in found.writes:
            # a file path in double quotes lexes as a quoted name: it is the file, not a table
            tables = {q(r) for r in found.reads if r != t and not any(ch in r for ch in ":/\\")}
            out.setdefault(q(t), set()).update(tables | files)
    return {t: sorted(v) for t, v in out.items() if v}


class Descriptions:
    """Descriptions per (schema, object) and per (schema, object, column), with the line each ends on."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], tuple[str, int]] = {}
        self.columns: dict[tuple[str, str], dict[str, tuple[str, int]]] = defaultdict(dict)

    def add(self, args: dict[str, str], end_line: int) -> None:
        if (args.get("@name") or "").lower() not in _DESC_NAMES or not args.get("@value"):
            return
        if (args.get("@level0type") or "").upper() != "SCHEMA" or not args.get("@level1name"):
            return
        key = ((args.get("@level0name") or "").lower(), args["@level1name"].lower())
        if (args.get("@level2type") or "").upper() == "COLUMN" and args.get("@level2name"):
            self.columns[key][args["@level2name"].lower()] = (args["@value"], end_line)
        elif not args.get("@level2type"):
            self.objects[key] = (args["@value"], end_line)

    def for_object(self, qualified: str) -> tuple[str | None, dict[str, str], int]:
        parts = qualified.split(".")
        key = (parts[-2] if len(parts) >= 2 else "dbo", parts[-1])
        obj = self.objects.get(key)
        cols = self.columns.get(key, {})
        last = max([obj[1] if obj else 0, *[v[1] for v in cols.values()]])
        return (obj[0] if obj else None), {c: v[0] for c, v in cols.items()}, last


# --------------------------------------------------------------------------- connector

class SqlConnector:
    name = "sql"
    extensions = (".sql",)
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        result = ConnectorResult()
        self._indexes: list[tuple[str, str]] = []  # (table, "Index: ...") from CREATE INDEX statements
        script_id = node_id("data", "script", classpath_path(ctx.path) or f"{ctx.source}/{ctx.path}")
        script_used = False
        statements = split_statements(ctx.text, ctx.sql_dialect)
        tsql = ctx.sql_dialect == "tsql"

        descs = Descriptions()
        if tsql:
            for sql, _start, end in statements:
                args = extended_property(sql)
                if args:
                    descs.add(args, end)

        def q(name: str) -> str:
            return qualify(name, ctx.database, ctx.sql_dialect)

        for sql, start, end in statements:
            if tsql:
                sql = static_view_definition(sql)
            header = module_header(sql) if tsql else None
            if header and header[0] in ("procedure", "function", "trigger"):
                self._module_scan(header, sql, ctx, start, end, result, q, descs)
                continue
            try:
                tree = parse_tsql_create(sql) if tsql and _CREATE_TABLE.match(sql) else                     sqlglot.parse_one(sql, read=ctx.sql_dialect)
            except Exception:  # unparseable dialect corner
                tree = None
                if header:  # T-SQL view sqlglot cannot read: fall back to the token scan
                    self._module_scan(header, sql, ctx, start, end, result, q, descs)
                elif not tsql:  # keep it searchable, add no graph facts
                    pid = passage_id(ctx.source, ctx.commit, ctx.path, start, end)
                    result.passages.append(self._passage(ctx, pid, start, end, "statement", ctx.path,
                                                         ["SQL STATEMENT (not parsed)"], sql))
                continue
            if tree is None:
                continue
            # sqlglot wraps a statement followed by a trailing comment in Block(Create,
            # Semicolon). It is still one CREATE, not an unparsed view without columns.
            if isinstance(tree, exp.Block):
                statements = [s for s in tree.expressions if not isinstance(s, exp.Semicolon)]
                if len(statements) == 1:
                    tree = statements[0]
            if isinstance(tree, exp.Create):
                kind = (tree.args.get("kind") or "").upper()
                if kind == "TABLE":
                    self._table(tree, sql, ctx, start, end, result, q, descs)
                elif kind == "VIEW":
                    self._view(tree, sql, ctx, start, end, result, q, descs)
                elif kind in ("PROCEDURE", "FUNCTION"):
                    self._routine(tree, kind.lower(), sql, ctx, start, end, result, q)
                elif kind == "INDEX":
                    self._index(sql, ctx, start, end, result, q)
                continue
            if header:  # parsed only as a generic Command
                self._module_scan(header, sql, ctx, start, end, result, q, descs)
                continue
            if isinstance(tree, (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Select)):
                reads, writes = _reads_writes(tree, q)
                if not reads and not writes:
                    continue
                script_used = True
                pid = passage_id(ctx.source, ctx.commit, ctx.path, start, end)
                for t in sorted(writes):
                    result.edges.append(Edge(src=script_id, dst=node_id("data", "table", t), type="writes", evidence=pid))
                for t in sorted(reads - writes):
                    result.edges.append(Edge(src=script_id, dst=node_id("data", "table", t), type="reads", evidence=pid))
                for t, col in _written_columns(tree, q):  # INSERT (a, b) and UPDATE ... SET a = ...: the columns named
                    result.edges.append(Edge(src=script_id, dst=node_id("data", "column", f"{t}.{col}"), type="writes",
                                             evidence=pid))
                head = [f"SQL {type(tree).__name__.upper()} in {ctx.path}"]
                if writes:
                    head.append("Writes: " + ", ".join(sorted(writes)))
                if reads - writes:
                    head.append("Reads: " + ", ".join(sorted(reads - writes)))
                result.passages.append(self._passage(ctx, pid, start, end, "statement", ctx.path, head, sql,
                                                     node=script_id))
        if script_used:
            result.nodes.append(Node(id=script_id, kind="script", layer="data",
                                     name=classpath_path(ctx.path) or ctx.path, source=ctx.source, path=ctx.path))
        # A table's indexes (a unique index is a rule: "no two pets of one owner share a name") belong in its
        # passage, where questions about that table find them.
        # Not passages of their own: short and full of table words, they crowded out the passages that answer.
        for p in result.passages:
            idx = [line for table, line in self._indexes if table == p.symbol]
            if p.kind == "table" and idx:
                head, _, body = p.text.partition("\n\n")
                p.text = f"{head}\n" + "\n".join(idx) + f"\n\n{body}"
        self._indexes = []
        return result

    def _index(self, sql, ctx, start, end, result: ConnectorResult, q) -> None:
        m = _CREATE_INDEX.search(sql)
        if not m:
            return
        unique, name, table, columns = bool(m.group(1)), m.group(2).strip('[]"'), q(table_name_text(m.group(3))), m.group(4)
        self._indexes.append((table, f"Index: {name}{' (UNIQUE)' if unique else ''} ON {table} "
                                     f"({' '.join(columns.split())}) (line {start})"))

    # ---------------------------------------------------------------- objects
    def _described(self, name: str, end: int, descs: Descriptions, head: list[str],
                   col_order: list[str] | None = None, display: dict[str, str] | None = None) -> int:
        """Add descriptions to a passage head; returns the passage's end line (covering them).
        display maps a lower-case column name to the name as written."""
        desc, col_descs, last = descs.for_object(name)
        if desc:
            head.append(f"Description: {desc}")
        if col_descs:
            order = [c for c in (col_order or []) if c in col_descs] + sorted(set(col_descs) - set(col_order or []))
            head.append("Column descriptions:")
            head.extend(f"- {(display or {}).get(c, c)}: {col_descs[c]}" for c in order)
        return max(end, last)

    def _table(self, tree: exp.Create, sql, ctx, start, end, result: ConnectorResult, q, descs) -> None:
        schema = tree.this
        tbl = schema.this if isinstance(schema, exp.Schema) else schema
        if not isinstance(tbl, exp.Table):
            return
        name = q(table_name(tbl))
        if name.split(".")[-1].startswith("#"):
            return
        tid = node_id("data", "table", name)
        col_defs = [cd for cd in (schema.expressions if isinstance(schema, exp.Schema) else [])
                    if isinstance(cd, exp.ColumnDef)]
        head = [_title("TABLE", written_name(tbl), name), f"File: {ctx.path}"]
        col_names = [cd.name.lower() for cd in col_defs]
        display = {cd.name.lower(): cd.name for cd in col_defs}
        columns: list[str] = []
        for cd in col_defs:
            ctype = cd.args.get("kind")
            columns.append(f"{cd.name} {ctype.sql(dialect=ctx.sql_dialect) if ctype else ''}".strip())
        head.append("Columns: " + ", ".join(columns))
        refs_text: list[str] = []
        ref_edges: list[tuple[str, str, list[str], list[str]]] = []
        for ref in tree.find_all(exp.Reference):
            target = ref.this
            ref_tbl = target.this if isinstance(target, exp.Schema) else target
            if not isinstance(ref_tbl, exp.Table):
                continue
            ref_name = q(table_name(ref_tbl))
            ref_cols = [e.name.lower() for e in target.expressions] if isinstance(target, exp.Schema) else []
            local_cols: list[str] = []
            cd = ref.find_ancestor(exp.ColumnDef)
            if cd is not None:
                local_cols = [cd.name.lower()]
            elif isinstance(ref.parent, exp.ForeignKey):
                local_cols = [e.name.lower() for e in ref.parent.expressions]
            ref_edges.append((tid, ref_name, local_cols, ref_cols))
            shown_ref = written_name(ref_tbl)
            shown_cols = [e.name for e in target.expressions] if isinstance(target, exp.Schema) else []
            refs_text.append(f"{','.join(display.get(c, c) for c in local_cols)} -> {shown_ref}({','.join(shown_cols)})")
        if refs_text:
            head.append("Foreign keys: " + "; ".join(refs_text))
        end = self._described(name, end, descs, head, col_names, display)
        pid = passage_id(ctx.source, ctx.commit, ctx.path, start, end)

        for cd, cname in zip(col_defs, col_names, strict=True):
            ctype = cd.args.get("kind")
            cid = node_id("data", "column", f"{name}.{cname}")
            result.nodes.append(Node(id=cid, kind="column", layer="data", name=f"{name}.{cname}",
                                     source=ctx.source, path=ctx.path, passage_id=pid,
                                     props={"table": name, "type": ctype.sql() if ctype else None}))
            result.edges.append(Edge(src=tid, dst=cid, type="contains", evidence=pid))
        unique_keys = [[cd.name.lower()] for cd in col_defs
                       if any(isinstance(x.kind, (exp.PrimaryKeyColumnConstraint, exp.UniqueColumnConstraint))
                              for x in cd.constraints)]
        if isinstance(schema, exp.Schema):
            for item in schema.expressions:
                for key in item.find_all(exp.PrimaryKey, exp.UniqueColumnConstraint):
                    inner = key.this
                    fields = key.expressions or (inner.expressions if isinstance(inner, exp.Schema) else [])
                    if fields and all(isinstance(f, (exp.Identifier, exp.Column)) for f in fields):
                        unique_keys.append([f.name.lower() for f in fields])
        history = _HISTORY_TABLE.search(sql)
        if history:  # a system-versioned table: its history table keeps the same columns, so it changes with it
            hist = q(".".join(p.strip("[]") for p in history.groups()).lower())
            result.edges.append(Edge(src=node_id("data", "table", hist), dst=tid, type="versions", evidence=pid))
            for cname in col_names:
                result.edges.append(Edge(src=node_id("data", "column", f"{hist}.{cname}"),
                                         dst=node_id("data", "column", f"{name}.{cname}"), type="versions", evidence=pid))
        for src_t, ref_name, local_cols, ref_cols in ref_edges:
            result.edges.append(Edge(src=src_t, dst=node_id("data", "table", ref_name), type="references",
                                     evidence=pid))
            for lc, rc in zip(local_cols, ref_cols or ["id"] * len(local_cols), strict=False):
                result.edges.append(Edge(src=node_id("data", "column", f"{name}.{lc}"),
                                         dst=node_id("data", "column", f"{ref_name}.{rc}"),
                                         type="references", evidence=pid))
        result.passages.append(self._passage(ctx, pid, start, end, "table", name, head, sql, node=tid))
        result.nodes.append(Node(id=tid, kind="table", layer="data", name=name, source=ctx.source, path=ctx.path,
                                 passage_id=pid, props={"columns": col_names, "database": ctx.database, "unique_keys": unique_keys}))

    def _view(self, tree: exp.Create, sql, ctx, start, end, result: ConnectorResult, q, descs) -> None:
        target = tree.this
        tbl = target.this if isinstance(target, exp.Schema) else target
        if not isinstance(tbl, exp.Table):
            return
        name = q(table_name(tbl))
        vid = node_id("data", "view", name)
        query = tree.expression
        tables: dict[str, str] = {}  # alias or name -> qualified table
        read_tables: set[str] = set()
        edges: list[Edge] = []
        out_cols: list[tuple[str, str, set[str]]] = []
        display: dict[str, str] = {}
        if query is not None:
            ctes = {c.alias_or_name.lower() for c in query.find_all(exp.CTE)}
            for t in query.find_all(exp.Table):
                raw = table_name(t)
                if raw in ctes:
                    continue
                tq = q(raw)
                read_tables.add(tq)
                tables[t.alias_or_name.lower()] = tq
                tables[t.name.lower()] = tq

            def owner_of(col: exp.Column) -> str | None:
                if col.table:
                    return tables.get(col.table.lower())
                return next(iter(read_tables)) if len(read_tables) == 1 else None

            seen: set[str] = set()
            for col in query.find_all(exp.Column):
                if not col.name or isinstance(col.this, exp.Star):
                    continue
                owner = owner_of(col)
                if owner is None:
                    continue
                cref = f"{owner}.{col.name.lower()}"
                if cref not in seen:
                    seen.add(cref)
                    edges.append(Edge(src=vid, dst=node_id("data", "column", cref), type="reads",
                                      props={"level": "column"}))

            # Output columns of the view, each linked to the source columns its expression reads,
            # so lineage continues column by column into BI models built on the view.
            for proj in getattr(query, "selects", []) or []:
                out = (proj.alias_or_name or "").lower()
                if not out or out == "*":
                    continue
                display[out] = proj.alias_or_name
                srcs: set[str] = set()
                for col in proj.find_all(exp.Column):
                    owner = owner_of(col)
                    if owner and col.name:
                        srcs.add(f"{owner}.{col.name.lower()}")
                out_cols.append((out, proj.sql(dialect=ctx.sql_dialect)[:200], srcs))
        head = [_title("VIEW", written_name(tbl), name), f"File: {ctx.path}", "Reads: " + ", ".join(sorted(read_tables))]
        if display:
            head.append("Columns: " + ", ".join(display.values()))
        end = self._described(name, end, descs, head, [c for c, _, _ in out_cols], display)
        pid = passage_id(ctx.source, ctx.commit, ctx.path, start, end)
        for t in sorted(read_tables):
            result.edges.append(Edge(src=vid, dst=node_id("data", "table", t), type="reads", evidence=pid))
        for e in edges:
            e.evidence = pid
            result.edges.append(e)
        for out, expression, srcs in out_cols:
            out_id = node_id("data", "column", f"{name}.{out}")
            result.nodes.append(Node(id=out_id, kind="column", layer="data", name=f"{name}.{out}",
                                     source=ctx.source, path=ctx.path, passage_id=pid,
                                     props={"table": name, "view": True, "expression": expression}))
            result.edges.append(Edge(src=vid, dst=out_id, type="contains", evidence=pid))
            for s in sorted(srcs):
                result.edges.append(Edge(src=out_id, dst=node_id("data", "column", s), type="reads",
                                         evidence=pid, props={"level": "column"}))
        result.passages.append(self._passage(ctx, pid, start, end, "view", name, head, sql, node=vid))
        result.nodes.append(Node(id=vid, kind="view", layer="data", name=name, source=ctx.source, path=ctx.path,
                                 passage_id=pid, props={"database": ctx.database}))

    def _routine(self, tree: exp.Create, kind: str, sql, ctx, start, end, result: ConnectorResult, q) -> None:
        target = tree.this
        tbl = target.this if isinstance(target, (exp.Schema, exp.UserDefinedFunction)) else target
        written = written_name(tbl) if isinstance(tbl, exp.Table) else (getattr(tbl, "name", "") or "")
        raw = written.lower()
        if not raw:
            return
        name = q(raw)
        rid = node_id("data", kind, name)
        pid = passage_id(ctx.source, ctx.commit, ctx.path, start, end)
        body = tree.expression
        reads, writes = _reads_writes(body, q) if body is not None else (set(), set())
        self._emit_module(kind, name, rid, pid, reads, writes, set(), set(), sql, ctx, start, end, result, [],
                          written=written)

    def _module_scan(self, header, sql, ctx, start, end, result: ConnectorResult, q, descs) -> None:
        """T-SQL procedure, function, trigger (or a view sqlglot cannot read), by token scan."""
        kind, raw = header
        name = q(raw)
        rid = node_id("data", kind, name)
        s = scan(sql)
        own = {name}
        reads = {q(n) for n in s.reads} - own
        writes = {q(n) for n in s.writes} - own
        calls = {q(n) for n in s.calls} - own
        functions = {q(n) for n in s.functions} - own
        extra: list[str] = []
        end = self._described(name, end, descs, extra)
        pid = passage_id(ctx.source, ctx.commit, ctx.path, start, end)
        # lets the graph tell which columns this code can touch: the names it uses, and where it takes whole rows
        stars = {q(n) for n in s.star_tables} | ({q(n) for n in s.dynamic.star_tables} if s.dynamic else set())
        uses = {"idents": sorted(s.names), "star_tables": stars}
        files = sorted({m.group(2) for m in _BULK_INSERT.finditer(sql)})
        for path in files:  # BULK INSERT table FROM 'file': the routine reads that file
            fid, fname = input_file(path)
            result.nodes.append(Node(id=fid, kind="file", layer="data", name=fname, source=ctx.source,
                                     props={"stated_path": path}))
            result.edges.append(Edge(src=rid, dst=fid, type="reads", evidence=pid,
                                     props={"method": "bulk-insert", "stated_path": path}))
            extra.append(f"Reads file: {fname} (stated path {path})")
        self._emit_module(kind, name, rid, pid, reads, writes, calls, functions, sql, ctx, start, end, result,
                          extra, method="token-scan", written=raw, uses=uses, pairs=statement_sources(sql, q))
        if s.dynamic is not None:  # names found only inside dynamic SQL strings: possible, not parsed
            d = s.dynamic

            def props(t: str) -> dict:
                return {"method": "dynamic-sql", "idents": uses["idents"], "star": t in stars}
            for t in sorted({q(n) for n in d.writes} - own - writes):
                result.edges.append(Edge(src=rid, dst=node_id("data", "table", t), type="writes", evidence=pid,
                                         confidence="possible", props=props(t)))
            for t in sorted({q(n) for n in d.reads} - own - reads - writes - {q(n) for n in d.writes}):
                result.edges.append(Edge(src=rid, dst=node_id("data", "table", t), type="reads", evidence=pid,
                                         confidence="possible", props=props(t)))
            for p in sorted({q(n) for n in d.calls} - own - calls):
                result.edges.append(Edge(src=rid, dst=node_id("data", "procedure", p), type="calls", evidence=pid,
                                         confidence="possible", props=props(p)))

    def _emit_module(self, kind, name, rid, pid, reads, writes, calls, functions, sql, ctx, start, end,
                     result: ConnectorResult, extra: list[str], method: str = "parser",
                     written: str | None = None, uses: dict | None = None,
                     pairs: dict[str, list[str]] | None = None) -> None:
        """pairs: for a routine with several loading statements, what each written table is loaded from."""
        props = {"method": method}
        stars = (uses or {}).get("star_tables", set())

        def table_props(t: str) -> dict:
            return {**props, "idents": uses["idents"], "star": t in stars} if uses else props
        for t in sorted(writes):
            sources = {"sources": pairs[t]} if pairs and pairs.get(t) else {}
            result.edges.append(Edge(src=rid, dst=node_id("data", "table", t), type="writes", evidence=pid,
                                     props={**table_props(t), **sources}))
        for t in sorted(reads - writes):
            result.edges.append(Edge(src=rid, dst=node_id("data", "table", t), type="reads", evidence=pid,
                                     props=table_props(t)))
        for p in sorted(calls):
            result.edges.append(Edge(src=rid, dst=node_id("data", "procedure", p), type="calls", evidence=pid,
                                     props=props))
        for f in sorted(functions):
            result.edges.append(Edge(src=rid, dst=node_id("data", "function", f), type="calls", evidence=pid,
                                     props=props))
        head = [_title(kind.upper(), written, name), f"File: {ctx.path}", *extra]
        if writes:
            head.append("Writes: " + ", ".join(sorted(writes)))
        if reads - writes:
            head.append("Reads: " + ", ".join(sorted(reads - writes)))
        if calls:
            head.append("Calls: " + ", ".join(sorted(calls)))
        if functions:
            head.append("Uses functions: " + ", ".join(sorted(functions)))
        result.passages.append(self._passage(ctx, pid, start, end, kind, name, head, sql, node=rid))
        result.nodes.append(Node(id=rid, kind=kind, layer="data", name=name, source=ctx.source, path=ctx.path,
                                 passage_id=pid, props={"database": ctx.database}))

    @staticmethod
    def _passage(ctx, pid, start, end, kind, symbol, head: list[str], sql: str, node: str | None = None) -> Passage:
        return Passage(id=pid, source=ctx.source, path=ctx.path, layer="data", language="sql", kind=kind,
                       symbol=symbol, start_line=start, end_line=end, commit=ctx.commit,
                       commit_date=ctx.commit_date, text="\n".join(head) + "\n\n" + sql, node_id=node)


def _written_columns(tree: exp.Expression, q=lambda n: n) -> list[tuple[str, str]]:
    """(table, column) pairs a DML statement names as it writes: INSERT INTO t (a, b), UPDATE t SET a = ..."""
    out: list[tuple[str, str]] = []
    for node in tree.find_all(exp.Insert, exp.Update):
        target = node.this
        cols: list[str] = []
        if isinstance(node, exp.Insert) and isinstance(target, exp.Schema):
            cols = [c.name.lower() for c in target.expressions if isinstance(c, exp.Identifier | exp.Column)]
            target = target.this
        elif isinstance(node, exp.Update):
            cols = [eq.this.name.lower() for eq in node.expressions if isinstance(eq, exp.EQ)
                    and isinstance(eq.this, exp.Column)]
        if isinstance(target, exp.Table) and not table_name(target).split(".")[-1].startswith(("#", "@")):
            out += [(q(table_name(target)), c) for c in cols if c]
    return list(dict.fromkeys(out))


def _reads_writes(tree: exp.Expression, q=lambda n: n) -> tuple[set[str], set[str]]:
    writes: set[str] = set()
    for node in tree.find_all(exp.Insert, exp.Update, exp.Delete, exp.Merge):
        target = node.this
        if isinstance(target, exp.Schema):
            target = target.this
        if isinstance(target, exp.Table):
            writes.add(q(table_name(target)))
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    reads = {q(table_name(t)) for t in tree.find_all(exp.Table) if table_name(t) not in ctes}
    drop = {n for n in reads | writes if n.split(".")[-1].startswith(("#", "@"))}
    return reads - drop, writes - drop
