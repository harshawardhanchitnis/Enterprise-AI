"""Data sandbox: a read-only copy of a demo database that agents may query, never change.

``build_sandbox`` loads SQL scripts (PostgreSQL syntax: the PetClinic schema and data, then the team's
analytics views) into a SQLite file, translating with sqlglot. SQLite has a single schema, so
``analytics.v_owner_contacts`` becomes ``v_owner_contacts``; queries are rewritten the same way.

``SandboxDB.select`` is the only way to read it, and code decides what may run:
  * exactly one statement, and it must be a SELECT (with optional WITH, UNION, INTERSECT, EXCEPT);
  * nothing that writes, defines or configures: no INSERT, UPDATE, DELETE, MERGE, CREATE, DROP, ALTER,
    PRAGMA, ATTACH or any other command, anywhere in the statement;
  * only tables and views that exist in the sandbox (plus the query's own CTEs);
  * a row cap (the query is wrapped in an outer LIMIT) and a time limit (SQLite progress handler);
  * the file is opened read-only, with ``PRAGMA query_only`` as a second lock.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlglot.errors import ErrorLevel

from eai.connectors.sql import split_statements

FORBIDDEN = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command,
             exp.Pragma, exp.Attach, exp.Detach, exp.Transaction, exp.Commit, exp.Rollback, exp.Set, exp.Copy,
             exp.Use, exp.Into)
SELECTS = (exp.Select, exp.Union, exp.Intersect, exp.Except)
_TRUNC_UNITS = {"month": "start of month", "year": "start of year"}
# Statements SQLite has no use for, or no way to run: left out of the sandbox and reported.
_SKIP = re.compile(
    r"\s*(CREATE\s+(OR\s+REPLACE\s+)?(UNIQUE\s+)?(INDEX|SCHEMA|FUNCTION|PROCEDURE|TRIGGER|EXTENSION|TYPE|SEQUENCE"
    r"|ROLE|USER)|ALTER\s+(SEQUENCE|ROLE|USER|SCHEMA)|GRANT|REVOKE|COMMENT\s+ON|SET|SELECT\s+setval)\b", re.I)
MAX_CELL = 500  # characters kept from one result cell: a joined column can fill one with millions
_LEADING_COMMENTS = re.compile(r"\A(\s*(--[^\n]*(\n|\Z)|/\*.*?\*/))*\s*", re.S)


class SandboxError(ValueError):
    """A query the sandbox refuses or cannot run; ``code`` says why."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _cell(value):
    """A result value as it may be shown or sent to a model: long text is cut, and says so."""
    if isinstance(value, (str, bytes)) and len(value) > MAX_CELL:
        return f"{value[:MAX_CELL]} … [cut, {len(value)} characters in all]"
    return value


def _sqlite_compat(tree: exp.Expression) -> exp.Expression:
    """Rewrite PostgreSQL constructs SQLite lacks: schema-qualified names, date_trunc."""
    for table in tree.find_all(exp.Table):  # one schema in SQLite: analytics.v_x -> v_x
        table.set("db", None)
        table.set("catalog", None)
    for node in list(tree.find_all(exp.DateTrunc, exp.TimestampTrunc)):
        unit = (node.args.get("unit").name if node.args.get("unit") is not None else "").lower()
        target = node.this
        if unit in _TRUNC_UNITS:
            node.replace(exp.Anonymous(this="DATE", expressions=[target, exp.Literal.string(_TRUNC_UNITS[unit])]))
        elif unit == "day":
            node.replace(exp.Anonymous(this="DATE", expressions=[target]))
    # YEAR(d), MONTH(d), DAY(d), EXTRACT(part FROM d) and T-SQL's DATEPART(part, d): SQLite has strftime only
    for node in list(tree.find_all(exp.Year, exp.Month, exp.Day, exp.Extract)):
        if isinstance(node, exp.Extract):
            part, target = node.this.name.lower(), node.expression
        else:
            part, target = type(node).__name__.lower(), node.this
        part = _PART_ALIASES.get(part, part)
        if part == "quarter":
            month = _strftime_int("%m", target)
            third = exp.Div(this=exp.Paren(this=exp.Add(this=month, expression=exp.Literal.number(2))),
                            expression=exp.Literal.number(3))
            node.replace(exp.Cast(this=third, to=exp.DataType.build("INTEGER")))
        elif part in _PART_FORMATS:
            node.replace(_strftime_int(_PART_FORMATS[part], target))
    return tree


_PART_FORMATS = {"year": "%Y", "month": "%m", "day": "%d", "hour": "%H", "minute": "%M", "second": "%S",
                 "dow": "%w", "doy": "%j", "week": "%W"}
_PART_ALIASES = {"yy": "year", "yyyy": "year", "mm": "month", "m": "month", "dd": "day", "d": "day",
                 "weekday": "dow", "dw": "dow", "dayofyear": "doy", "dy": "doy", "wk": "week", "ww": "week",
                 "qq": "quarter", "q": "quarter", "hh": "hour", "mi": "minute", "ss": "second"}


def _strftime_int(fmt: str, target: exp.Expression) -> exp.Expression:
    return exp.Cast(this=exp.Anonymous(this="STRFTIME", expressions=[exp.Literal.string(fmt), target]),
                    to=exp.DataType.build("INTEGER"))


def _to_sqlite(sql: str) -> str | None:
    """One PostgreSQL statement as SQLite, or None when the sandbox leaves it out (indexes, functions, ...)."""
    sql = _LEADING_COMMENTS.sub("", sql)
    if _SKIP.match(sql):
        return None
    if re.match(r"\s*INSERT\b", sql, re.I):  # plain data rows: translate the two differences directly
        sql = re.sub(r"\s+ON\s+CONFLICT\b.*?DO\s+NOTHING\s*$", "", sql, flags=re.I | re.S)
        return re.sub(r"\(\s*DEFAULT\s*,", "(NULL,", sql, flags=re.I)
    tree = sqlglot.parse_one(sql, read="postgres")
    if isinstance(tree, exp.Create):
        tree.set("replace", False)
    return _sqlite_compat(tree).sql(dialect="sqlite", unsupported_level=ErrorLevel.IGNORE)


@dataclass
class BuildReport:
    database: Path
    counts: dict[str, int]  # rows per table and view
    statements: int  # statements run
    skipped: list[str]  # the first words of each statement left out


def build_sandbox(database: Path, scripts: list[Path]) -> BuildReport:
    """(Re)build the sandbox file from the scripts. It is written to a temporary file and swapped in at
    the end, so a failed build never leaves a half-built sandbox behind."""
    if not scripts:
        raise ValueError("No sandbox scripts are configured (sandbox.scripts in config/settings.yaml).")
    database.parent.mkdir(parents=True, exist_ok=True)
    handle, filename = tempfile.mkstemp(prefix=f"{database.stem}.", suffix=".building", dir=database.parent)
    os.close(handle)
    tmp = Path(filename)
    run, skipped = 0, []
    try:
        with closing(sqlite3.connect(tmp)) as conn:
            for script in scripts:
                if not script.exists():
                    raise FileNotFoundError(f"sandbox script not found: {script} (run scripts/fetch_demo_estate.py)")
                for sql, start, _end in split_statements(script.read_text(encoding="utf-8-sig"), "postgres"):
                    statement = _to_sqlite(sql)
                    if not statement:
                        skipped.append(" ".join(_LEADING_COMMENTS.sub("", sql).split()[:2]))
                        continue
                    try:
                        conn.execute(statement)
                    except sqlite3.Error as exc:
                        raise ValueError(f"{script.name} line {start}: SQLite refused the translated statement: {exc}") from exc
                    run += 1
            conn.commit()
            counts = {name: conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                      for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') "
                                                  "AND name NOT LIKE 'sqlite_%' ORDER BY name")}
        tmp.replace(database)
    finally:
        tmp.unlink(missing_ok=True)
    return BuildReport(database=database, counts=counts, statements=run, skipped=skipped)


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list]
    truncated: bool
    executed_sql: str


class SandboxDB:
    def __init__(self, database: Path, max_rows: int = 200, timeout_ms: int = 2000, dialect: str = "postgres"):
        if not database.exists():
            raise SandboxError("unavailable", f"The sandbox database {database} does not exist; run `eai sandbox build`.")
        self.database = database
        self.max_rows = max_rows
        self.timeout_ms = timeout_ms
        self.dialect = dialect  # queries are read in this dialect first (T-SQL for a SQL Server sample), then SQLite's
        self._objects: list[dict] | None = None
        # Warehouse tables copied beside the transactional ones keep their schema in the name (Fact.Sale is
        # the table Fact_Sale): "schema.table" (lower case) -> the sandbox name. From the JSON beside the file.
        self.qualified: dict[str, str] = {}
        try:
            meta = json.loads(database.with_suffix(".json").read_text(encoding="utf-8"))
            self.qualified = {k.lower(): v for k, v in ((meta.get("warehouse") or {}).get("qualified") or {}).items()}
        except (OSError, ValueError):
            pass

    def sandbox_name(self, name: str) -> str:
        """The sandbox's table name for a name as written: Fact.Sale or WideWorldImportersDW.Fact.Sale is
        Fact_Sale; Sales.Orders is Orders."""
        parts = [p.strip('[]"') for p in name.split(".")]
        return self.qualified.get(".".join(parts[-2:]).lower(), parts[-1])

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database.absolute().as_uri() + "?mode=ro", uri=True)
        conn.execute("PRAGMA query_only = ON")
        return conn

    def objects(self) -> list[dict]:
        """Tables and views, with their columns and row counts (read once: the file never changes)."""
        if self._objects is None:
            self._objects = self._read_objects()
        return [dict(o) for o in self._objects]

    def _read_objects(self) -> list[dict]:
        with closing(self._connect()) as conn:
            names = conn.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table','view') "
                                 "AND name NOT LIKE 'sqlite_%' ORDER BY type, name").fetchall()
            out = []
            for name, kind in names:
                cols = [{"name": r[1], "type": r[2] or None} for r in conn.execute(f'PRAGMA table_info("{name}")')]
                rows = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                out.append({"name": name, "kind": kind, "columns": cols, "rows": rows})
        return out

    def describe(self, name: str, sample: int = 3) -> dict:
        wanted = self.sandbox_name(name).lower()  # analytics.v_owner_contacts -> v_owner_contacts
        for obj in self.objects():
            if obj["name"].lower() == wanted:
                with closing(self._connect()) as conn:
                    cur = conn.execute(f'SELECT * FROM "{obj["name"]}" LIMIT {int(sample)}')
                    obj["sample_rows"] = [[_cell(v) for v in r] for r in cur.fetchall()]
                return obj
        raise SandboxError("not_found", f"No table or view named '{name}' in the sandbox.")

    def check(self, sql: str) -> str:
        """The statement as SQLite, if it may run; raises SandboxError otherwise."""
        statements, error = None, None
        for dialect in dict.fromkeys((self.dialect, "sqlite")):
            try:
                statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
                break
            except sqlglot.errors.SqlglotError as exc:  # TokenError too: an unclosed quote
                error = error or exc
        if statements is None:
            raise SandboxError("invalid_sql", f"The SQL could not be parsed: {str(error).splitlines()[0]}") from error
        if len(statements) != 1:
            raise SandboxError("unsafe_sql", "Exactly one statement is allowed.")
        tree = statements[0]
        root = tree.this if isinstance(tree, exp.With) else tree
        if not isinstance(root, SELECTS):
            raise SandboxError("unsafe_sql", "Only SELECT queries may run in the sandbox.")
        bad = next((n for n in tree.walk() if isinstance(n, FORBIDDEN)), None)
        if bad is not None:
            raise SandboxError("unsafe_sql", f"{type(bad).__name__.upper()} is not allowed in the sandbox.")
        known = {o["name"].lower() for o in self.objects()}
        ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
        for table in tree.find_all(exp.Table):  # a warehouse table written with its schema: Fact.Sale -> Fact_Sale
            mapped = self.qualified.get(f"{table.db}.{table.name}".lower()) if table.db else None
            if mapped:
                table.set("this", exp.to_identifier(mapped, quoted=True))
        for table in tree.find_all(exp.Table):
            if table.name and table.name.lower() not in known | ctes:
                raise SandboxError("not_found", f"No table or view named '{table.sql()}' in the sandbox. "
                                                f"Known: {', '.join(sorted(known))}.")
        return _sqlite_compat(tree).sql(dialect="sqlite", unsupported_level=ErrorLevel.IGNORE)

    def filter_values(self, table: str, key: str, label: str) -> list[tuple]:
        """Read a bounded, explicitly registered lookup using only columns in this sandbox."""
        obj = next((o for o in self.objects() if o["name"].casefold() == table.casefold()), None)
        names = {c["name"].casefold() for c in obj["columns"]} if obj else set()
        if not {key.casefold(), label.casefold()} <= names:
            raise SandboxError("filter_config", f"Invalid named filter lookup {table}.{label}/{key}.")
        quoted = [sqlglot.exp.to_identifier(value, quoted=True).sql(dialect="sqlite") for value in (key, label, table)]
        with closing(self._connect()) as conn:
            rows = conn.execute(f"SELECT DISTINCT {quoted[0]}, {quoted[1]} FROM {quoted[2]} LIMIT 1001").fetchall()
        if len(rows) > 1000:
            raise SandboxError("filter_config", f"Named filter lookup {table} exceeds 1000 unique values.")
        return rows

    def select(self, sql: str, max_rows: int | None = None) -> QueryResult:
        limit = max(1, min(int(max_rows or self.max_rows), self.max_rows))
        inner = self.check(sql)
        wrapped = f"SELECT * FROM ({inner}) AS sandbox_query LIMIT {limit + 1}"
        deadline = time.monotonic() + self.timeout_ms / 1000
        with closing(self._connect()) as conn:
            conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 1000)
            try:
                cur = conn.execute(wrapped)
                rows = [[_cell(v) for v in r] for r in cur.fetchmany(limit + 1)]
            except sqlite3.OperationalError as exc:
                if "interrupted" in str(exc):
                    raise SandboxError("timeout", f"The query ran longer than {self.timeout_ms} ms and was stopped.") from exc
                raise SandboxError("invalid_sql", f"SQLite refused the query: {exc}") from exc
            columns = [d[0] for d in cur.description or []]
        return QueryResult(columns=columns, rows=rows[:limit], truncated=len(rows) > limit, executed_sql=wrapped)
