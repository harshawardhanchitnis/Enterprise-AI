"""MCP server data-sandbox (read only): the PetClinic sample database, queried with checked SELECTs."""

from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from pydantic import BaseModel, Field

from eai.config import SandboxConfig
from eai.mcp.common import READ_ONLY, fail
from eai.sandbox import SandboxDB, SandboxError

NOTE = ("SQLite copy of the PostgreSQL schema; schema qualifiers are optional (analytics.v_x and v_x are the "
        "same). One SELECT per call; rows are capped and slow queries are stopped.")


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
    note: str
    tables: list[TableInfo]


class TableDetail(BaseModel):
    name: str
    kind: Literal["table", "view"]
    rows: int
    columns: list[Column]
    sample_rows: list[list[Any]]


class Rows(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool = Field(description="True when more rows matched than were returned")
    executed_sql: str = Field(description="The query exactly as it ran in the sandbox")


def build(cfg: SandboxConfig) -> FastMCP:
    mcp = FastMCP("data-sandbox", mask_error_details=True, instructions=(
        f"Read-only sample data for the '{cfg.system}' system. {NOTE} Use list_tables first."))

    def db() -> SandboxDB:
        try:
            return SandboxDB(cfg.database, cfg.max_rows, cfg.timeout_ms)
        except SandboxError as exc:
            fail(exc.code, "The data sandbox has not been built.", "Run `eai sandbox build`.")

    def run(fn):
        try:
            return fn()
        except SandboxError as exc:
            hint = {"unsafe_sql": "Only one read-only SELECT (or WITH ... SELECT) is allowed.",
                    "not_found": "Call list_tables for the names.",
                    "timeout": "Narrow the query (filters, fewer joins).",
                    "invalid_sql": "Check names with describe_table; SQLite functions apply."}.get(exc.code)
            fail(exc.code, str(exc), hint)

    @mcp.tool(annotations=READ_ONLY)
    def list_tables() -> Catalog:
        """Every table and view in the sandbox, with column names and row counts."""
        objs = run(lambda: db().objects())
        return Catalog(system=cfg.system, note=NOTE, tables=[
            TableInfo(name=o["name"], kind=o["kind"], columns=[c["name"] for c in o["columns"]], rows=o["rows"])
            for o in objs])

    @mcp.tool(annotations=READ_ONLY)
    def describe_table(name: Annotated[str, Field(min_length=1, max_length=200, description="Table or view, e.g. owners or analytics.v_owner_contacts")]) -> TableDetail:
        """A table's or view's columns, row count and a few sample rows."""
        o = run(lambda: db().describe(name))
        return TableDetail(name=o["name"], kind=o["kind"], rows=o["rows"],
                           columns=[Column(**c) for c in o["columns"]], sample_rows=o["sample_rows"])

    @mcp.tool(annotations=READ_ONLY)
    def run_select(
        sql: Annotated[str, Field(min_length=1, max_length=4000, description="One SELECT (PostgreSQL or SQLite syntax)")],
        max_rows: Annotated[int, Field(ge=1, le=200)] = 50,
    ) -> Rows:
        """Run one read-only SELECT against the sample data and return the rows."""
        r = run(lambda: db().select(sql, max_rows))
        return Rows(columns=r.columns, rows=r.rows, row_count=len(r.rows), truncated=r.truncated,
                    executed_sql=r.executed_sql)

    return mcp
