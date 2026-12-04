"""MCP server data-sandbox (read only): the demo systems' sample databases, queried with checked SELECTs.

One SQLite copy per system (PetClinic's sample rows; WideWorldImporters restored from Microsoft's backup).
Every tool takes an optional ``system``. Without one, describe_table and run_select use the one sample
database that holds every table the call names, and list_tables lists the first database and names the rest.
"""

from typing import Annotated, Any, Literal

import sqlglot
from fastmcp import FastMCP
from pydantic import BaseModel, Field
from sqlglot import exp

from eai.config import SandboxConfig
from eai.mcp.common import READ_ONLY, fail
from eai.sandbox import SandboxDB, SandboxError

NOTE = ("SQLite copy of the system's database; schema qualifiers are optional (analytics.v_x and v_x, Sales.Orders "
        "and Orders, are the same). One SELECT per call, in the system's own SQL dialect or SQLite's; rows are "
        "capped and slow queries are stopped. Aggregate in SQL (COUNT, SUM, GROUP BY) rather than reading rows.")
COLUMNS_IN_CATALOG = 160  # beyond this many columns in all, list_tables leaves them to describe_table


class Column(BaseModel):
    name: str
    type: str | None


class TableInfo(BaseModel):
    name: str
    kind: Literal["table", "view"]
    columns: list[str]
    rows: int


class Catalog(BaseModel):
    system: str
    dialect: str
    note: str
    tables: list[TableInfo]
    other_systems: list[str] = Field(default_factory=list, description="Other sample databases (pass system=...)")


class TableDetail(BaseModel):
    name: str
    system: str
    kind: Literal["table", "view"]
    rows: int
    columns: list[Column]
    sample_rows: list[list[Any]]


class Rows(BaseModel):
    system: str
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool = Field(description="True when more rows matched than were returned")
    executed_sql: str = Field(description="The query exactly as it ran in the sandbox")


def build(cfgs: SandboxConfig | list[SandboxConfig] | dict[str, SandboxConfig]) -> FastMCP:
    if isinstance(cfgs, SandboxConfig):
        cfgs = [cfgs]
    boxes: dict[str, SandboxConfig] = dict(cfgs) if isinstance(cfgs, dict) else {c.system: c for c in cfgs}
    names = list(boxes)
    mcp = FastMCP("data-sandbox", mask_error_details=True, instructions=(
        f"Read-only sample data for the systems {names}. {NOTE} Use list_tables first."))
    dbs: dict[str, SandboxDB] = {}

    def db(system: str) -> SandboxDB:
        if system not in boxes:
            fail("unknown_system", f"No sample database for system '{system}'.", f"Use one of {names}.")
        if system not in dbs:
            cfg = boxes[system]
            try:
                dbs[system] = SandboxDB(cfg.database, cfg.max_rows, cfg.timeout_ms, cfg.dialect)
            except SandboxError as exc:
                fail(exc.code, f"The {system} data sandbox has not been built.",
                     f"Run `eai sandbox build --system {system}`.")
        return dbs[system]

    def built() -> list[str]:
        return [s for s, c in boxes.items() if c.database.exists()]

    def run(fn):
        try:
            return fn()
        except SandboxError as exc:
            hint = {"unsafe_sql": "Only one read-only SELECT (or WITH ... SELECT) is allowed.",
                    "not_found": "Call list_tables for the names.",
                    "timeout": "Narrow the query (filters, fewer joins).",
                    "invalid_sql": "Check names with describe_table; SQLite functions apply."}.get(exc.code)
            fail(exc.code, str(exc), hint)

    def known(system: str) -> set[str]:
        return {o["name"].lower() for o in run(lambda: db(system).objects())}

    def pick(system: str | None, tables: list[str]) -> str:
        """The system asked for; else the one sample database holding every named table."""
        if system:
            db(system)
            return system
        available = built()
        if not available:
            fail("unavailable", "No data sandbox has been built.", "Run `eai sandbox build`.")
        wanted = {t.split(".")[-1].strip('[]"').lower() for t in tables if t}
        holding = [s for s in available if wanted and wanted <= known(s)]
        if len(holding) == 1:
            return holding[0]
        if len(available) == 1:
            return available[0]
        if not holding:
            fail("not_found", f"No sample database holds all of {sorted(wanted)}.",
                 f"Call list_tables with system set to one of {available}.")
        fail("ambiguous_system", f"Several sample databases hold {sorted(wanted)}: {holding}.", "Pass system.")

    def tables_in(sql: str, dialect: str) -> list[str]:
        for d in dict.fromkeys((dialect, "sqlite", "tsql", "postgres")):
            try:
                tree = sqlglot.parse_one(sql, read=d)
                ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
                return [t.name for t in tree.find_all(exp.Table) if t.name and t.name.lower() not in ctes]
            except sqlglot.errors.SqlglotError:
                continue
        return []

    System = Annotated[str | None, Field(description=f"Which sample database: one of {names}")]

    @mcp.tool(annotations=READ_ONLY)
    def list_tables(system: System = None) -> Catalog:
        """Every table and view in one sample database, with column names and row counts."""
        system = system or (built() or names)[0]
        objs = run(lambda: db(system).objects())
        wide = sum(len(o["columns"]) for o in objs) > COLUMNS_IN_CATALOG
        note = NOTE + (" Column names: call describe_table." if wide else "")
        return Catalog(system=system, dialect=boxes[system].dialect, note=note,
                       other_systems=[s for s in built() if s != system],
                       tables=[TableInfo(name=o["name"], kind=o["kind"], rows=o["rows"],
                                         columns=[] if wide else [c["name"] for c in o["columns"]]) for o in objs])

    @mcp.tool(annotations=READ_ONLY)
    def describe_table(name: Annotated[str, Field(min_length=1, max_length=200, description="Table or view, e.g. owners, analytics.v_owner_contacts or Sales.Orders")],
                       system: System = None) -> TableDetail:
        """A table's or view's columns, row count and a few sample rows."""
        system = pick(system, [name])
        o = run(lambda: db(system).describe(name))
        return TableDetail(name=o["name"], system=system, kind=o["kind"], rows=o["rows"],
                           columns=[Column(**c) for c in o["columns"]], sample_rows=o["sample_rows"])

    @mcp.tool(annotations=READ_ONLY)
    def run_select(
        sql: Annotated[str, Field(min_length=1, max_length=4000, description="One SELECT (the system's dialect, or SQLite)")],
        max_rows: Annotated[int, Field(ge=1, le=200)] = 50,
        system: System = None,
    ) -> Rows:
        """Run one read-only SELECT against a sample database and return the rows."""
        system = pick(system, tables_in(sql, boxes[system].dialect if system in boxes else "postgres"))
        r = run(lambda: db(system).select(sql, max_rows))
        return Rows(system=system, columns=r.columns, rows=r.rows, row_count=len(r.rows), truncated=r.truncated,
                    executed_sql=r.executed_sql)

    return mcp
