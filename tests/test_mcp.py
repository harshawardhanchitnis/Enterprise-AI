"""The data sandbox and the four MCP servers, called through an in-memory MCP client."""

import asyncio
import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest
from fastmcp import Client

from eai.config import SandboxConfig
from eai.mcp import SERVERS, build_servers
from eai.mcp.change_desk import ChangeDesk
from eai.mcp.change_desk import build as build_change_desk
from eai.mcp.common import parse_error
from eai.runtime import build_runtime
from eai.sandbox import SandboxDB, SandboxError, build_sandbox

FIXTURES = Path(__file__).parent / "fixtures"
SCRIPTS = [FIXTURES / "mini" / "app" / "db" / "schema.sql", FIXTURES / "mini" / "analytics" / "views.sql",
           FIXTURES / "sandbox" / "data.sql"]


def call(server, tool: str, args: dict | None = None):
    async def go():
        async with Client(server) as c:
            return await c.call_tool(tool, args or {}, raise_on_error=False)
    return asyncio.run(go())


def error_of(result) -> dict:
    assert result.is_error
    return parse_error(result.content[0].text)


@pytest.fixture(scope="module")
def sandbox(tmp_path_factory):
    db = tmp_path_factory.mktemp("sandbox") / "shop.db"
    report = build_sandbox(db, SCRIPTS)
    return SandboxConfig(database=db, system="shop", scripts=SCRIPTS, max_rows=5, timeout_ms=300), report


@pytest.fixture(scope="module")
def servers(indexed, sandbox, tmp_path_factory):
    settings, _ = indexed
    desk = tmp_path_factory.mktemp("desk") / "change_desk.db"
    settings = replace(settings, sandbox=sandbox[0], agents=replace(settings.agents, change_desk=desk))
    rt = build_runtime(settings, reranker=None, llm=None)
    yield build_servers(settings, rt), rt
    rt.close()


# ------------------------------------------------------------------ sandbox
def test_sandbox_build_translates_postgres(sandbox):
    cfg, report = sandbox
    assert report.counts["customers"] == 3 and report.counts["orders"] == 3  # ON CONFLICT row loaded too
    assert report.counts["deliveries"] == 3  # DEFAULT ids became NULL, so SQLite numbered them
    assert {"CREATE INDEX", "CREATE FUNCTION"} <= set(report.skipped)  # SQLite has no use for them
    rows = SandboxDB(cfg.database).select("SELECT * FROM reporting.v_deliveries_by_month ORDER BY 1").rows
    assert rows == [["2024-01-01", 2], ["2024-02-01", 1]]  # date_trunc('month', ...) rewritten for SQLite


@pytest.mark.parametrize("sql, code", [
    ("DELETE FROM customers", "unsafe_sql"),
    ("UPDATE customers SET phone = NULL", "unsafe_sql"),
    ("SELECT 1; DROP TABLE customers", "unsafe_sql"),
    ("WITH x AS (SELECT 1) INSERT INTO orders SELECT * FROM x", "unsafe_sql"),
    ("SELECT * INTO copy FROM customers", "unsafe_sql"),
    ("CREATE TABLE t AS SELECT * FROM customers", "unsafe_sql"),
    ("PRAGMA writable_schema = 1", "unsafe_sql"),
    ("ATTACH DATABASE 'other.db' AS other", "unsafe_sql"),  # read as SQLite: ATTACH is refused by name
    ("SELECT * FROM sqlite_master", "not_found"),
    ("SELECT * FROM secrets", "not_found"),
    ("SELECT load_extension('evil')", "invalid_sql"),
    ("SELECT FROM WHERE", "invalid_sql"),
    ("SELECT id FROM customers WHERE full_name = 'O'Brien'", "invalid_sql"),  # the quote is never closed
])
def test_sandbox_refuses_anything_but_one_select(sandbox, sql, code):
    cfg, _ = sandbox
    before = hashlib.sha256(cfg.database.read_bytes()).hexdigest()
    with pytest.raises(SandboxError) as exc:
        SandboxDB(cfg.database).select(sql)
    assert exc.value.code == code
    assert hashlib.sha256(cfg.database.read_bytes()).hexdigest() == before


def test_sandbox_cuts_a_result_cell_that_holds_a_whole_column(sandbox):
    cfg, _ = sandbox
    cell = SandboxDB(cfg.database).select("SELECT hex(zeroblob(50000)) AS joined, 'short' AS other").rows[0]
    assert cell[0].startswith("0000") and len(cell[0]) < 600 and "100000 characters in all" in cell[0]
    assert cell[1] == "short"


def test_sandbox_caps_rows_and_stops_slow_queries(sandbox):
    cfg, _ = sandbox
    db = SandboxDB(cfg.database, max_rows=2, timeout_ms=200)
    r = db.select("SELECT full_name FROM customers ORDER BY id", max_rows=50)  # asks for more than the cap
    assert len(r.rows) == 2 and r.truncated and r.executed_sql.endswith("LIMIT 3")
    with pytest.raises(SandboxError) as exc:
        db.select("WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT count(*) FROM r")
    assert exc.value.code == "timeout"


# -------------------------------------------------------------- MCP servers
def test_every_tool_publishes_schemas_and_only_change_desk_writes(servers):
    async def tools(server):
        async with Client(server) as c:
            return await c.list_tools()
    for name in SERVERS:
        listed = asyncio.run(tools(servers[0][name]))
        assert listed and all(t.output_schema and t.input_schema for t in listed), name
        writers = {t.name for t in listed if not t.annotations.read_only_hint}
        assert writers == ({"file_ticket"} if name == "change-desk" else set()), name


def test_knowledge_search_tools(servers):
    srv = servers[0]["knowledge-search"]
    r = call(srv, "search", {"query": "customer phone number", "top_k": 3})
    hits = r.structured_content["hits"]
    assert not r.is_error and 1 <= len(hits) <= 3 and all(h["id"] and h["excerpt"] for h in hits)
    p = call(srv, "get_passage", {"id": hits[0]["id"], "max_chars": 200}).structured_content
    assert p["id"] == hits[0]["id"] and len(p["text"]) <= 200
    assert error_of(call(srv, "get_passage", {"id": "nope"}))["code"] == "not_found"
    assert error_of(call(srv, "search", {"query": "x", "systems": ["nope"]}))["code"] == "unknown_system"
    assert call(srv, "search", {"query": ""}).is_error  # input schema: min_length


def test_knowledge_graph_tools(servers):
    srv = servers[0]["knowledge-graph"]
    found = call(srv, "find_nodes", {"query": "customers.phone"}).structured_content["result"]
    assert found[0]["id"] == "data:column:customers.phone"
    node = call(srv, "get_node", {"id": "data:table:customers"}).structured_content
    assert node["used_by"] and all(e["dst"] == "data:table:customers" for e in node["used_by"])
    impact = call(srv, "impact", {"id": "data:column:customers.phone"}).structured_content
    reached = {i["id"] for i in impact["items"]}
    assert "data:view:reporting.v_customer_phones" in reached and all(i["via"] for i in impact["items"])
    deps = call(srv, "dependencies", {"id": "data:view:reporting.v_order_totals"}).structured_content
    assert {"data:table:orders", "data:table:customers"} <= {i["id"] for i in deps["items"]}
    err = error_of(call(srv, "impact", {"id": "data:table:customer"}))
    assert err["code"] == "not_found" and "data:table:customers" in err["hint"]


def test_data_sandbox_tools(servers):
    srv = servers[0]["data-sandbox"]
    catalog = call(srv, "list_tables").structured_content
    assert catalog["system"] == "shop" and {"customers", "v_customer_phones"} <= {t["name"] for t in catalog["tables"]}
    t = call(srv, "describe_table", {"name": "reporting.v_customer_phones"}).structured_content
    assert t["kind"] == "view" and [c["name"] for c in t["columns"]] == ["full_name", "phone"] and t["sample_rows"]
    rows = call(srv, "run_select", {"sql": "SELECT count(*) AS n FROM customers WHERE email_address IS NULL"})
    assert rows.structured_content["rows"] == [[1]]
    assert error_of(call(srv, "run_select", {"sql": "DROP TABLE customers"}))["code"] == "unsafe_sql"
    assert error_of(call(srv, "describe_table", {"name": "secrets"}))["code"] == "not_found"


def test_change_desk_files_only_with_an_approval_for_that_exact_payload(servers, tmp_path):
    from eai.control import ControlStore
    from eai.control.approvals import ApprovalSigner, payload_hash
    from eai.mcp.change_desk import TicketPayload

    srv, rt = servers[0]["change-desk"], servers[1]
    signer = ApprovalSigner.from_key_file(rt.settings.agents.approval_key)
    control = ControlStore(rt.settings.agents.control_db, signer)
    pid = rt.store.passages[0].id
    payload = TicketPayload(title="Mask customer phone numbers", summary="Mask customers.phone in the reporting "
                            "view, which shares it with the BI report.", priority="high",
                            affected=["data:column:customers.phone"], evidence=[pid]).model_dump()
    request = control.propose("thread-1", "file_ticket", payload, "thread-1:ticket", "action-agent")
    key = f"{request.thread_id}:{request.id}"
    token = signer.sign(payload_hash(payload), "Asha (approver)", request.id)
    args = {**payload, "approval": token, "idempotency_key": key}
    assert error_of(call(srv, "file_ticket", args))["code"] == "approval_voided"
    control.approve(request.id, "Asha (approver)")
    args["approval"] = control.token(request.id)

    assert error_of(call(srv, "file_ticket", {**args, "approval": "x.y"}))["code"] == "approval_invalid"
    forged = ApprovalSigner(b"someone-elses-key-0123456789").sign(payload_hash(payload), "agent", request.id)
    assert error_of(call(srv, "file_ticket", {**args, "approval": forged}))["code"] == "approval_invalid"
    edited = {**args, "priority": "low"}  # changed after approval: the hash differs, so the approval is void
    assert error_of(call(srv, "file_ticket", edited))["code"] == "approval_mismatch"
    assert error_of(call(srv, "file_ticket", {**args, "idempotency_key": "different-thread"}))[
        "code"] == "approval_voided"
    control.edit(request.id, {**payload, "priority": "low"}, "Asha (approver)")
    assert error_of(call(srv, "file_ticket", args))["code"] == "approval_voided"
    control.edit(request.id, payload, "Asha (approver)")
    control.approve(request.id, "Asha (approver)")
    args["approval"] = control.token(request.id)
    assert call(srv, "list_tickets").structured_content["result"] == []  # nothing was filed

    first = call(srv, "file_ticket", args).structured_content
    again = call(srv, "file_ticket", args).structured_content  # a resumed workflow repeats the call
    assert first["status"] == "open" and first["id"] == again["id"] and first["approved_by"] == "Asha (approver)"
    assert first["approval_hash"] == payload_hash(payload) and first["created_by"] == "action-agent"
    assert [t["id"] for t in call(srv, "list_tickets").structured_content["result"]] == [first["id"]]
    assert call(srv, "get_ticket", {"id": first["id"]}).structured_content["title"] == payload["title"]
    assert error_of(call(srv, "get_ticket", {"id": "CHG-9999"}))["code"] == "not_found"
    bad = {**payload, "evidence": ["made-up"]}
    request = control.propose("thread-2", "file_ticket", bad, "thread-2:ticket", "action-agent")
    control.approve(request.id, "Asha (approver)")
    assert error_of(call(srv, "file_ticket", {
        **bad, "approval": control.token(request.id), "idempotency_key": f"{request.thread_id}:{request.id}",
    }))[
        "code"] == "unknown_evidence"
    # Nothing can approve, edit, close or delete a ticket: the tracker has no such tools.
    assert {"approve_ticket", "update_ticket", "delete_ticket", "close_ticket"}.isdisjoint(
        {t.name for t in asyncio.run(_list(srv))})
    # Without index checks (an IDE using the server alone) it still refuses a ticket with no evidence.
    bare = build_change_desk(ChangeDesk(tmp_path / "desk.db"), signer)
    assert call(bare, "file_ticket", {**args, "evidence": []}).is_error


async def _list(server):
    async with Client(server) as c:
        return await c.list_tools()


def test_unexpected_errors_are_masked(sandbox, tmp_path):
    cfg, _ = sandbox
    from eai.mcp import data_sandbox

    srv = data_sandbox.build(SandboxConfig(database=tmp_path / "missing.db"))
    err = error_of(call(srv, "list_tables"))
    assert err["code"] == "unavailable" and "eai sandbox build" in err["hint"]
    assert str(tmp_path) not in json.dumps(err)  # no local paths leak to a model


def test_models_may_send_lists_as_json_text_and_filter_nodes_by_system(servers):
    srv = servers[0]["knowledge-graph"]
    shop = call(srv, "find_nodes", {"query": "customers", "systems": '["shop"]'}).structured_content["result"]
    assert shop and all(n["id"].startswith(("data:table:customers", "data:column:customers", "code:", "data:function"))
                        for n in shop)
    views = call(srv, "find_nodes", {"query": "customer", "systems": "analytics"}).structured_content["result"]
    assert views and all("reporting." in n["id"] for n in views)
    assert error_of(call(srv, "find_nodes", {"query": "x", "systems": ["nope"]}))["code"] == "unknown_system"
    hits = call(servers[0]["knowledge-search"], "search", {"query": "phone", "systems": '["shop"]'})
    assert not hits.is_error and hits.structured_content["systems"] == ["shop"]


# ------------------------------------------------------------------ Phase 4: several sample databases
@pytest.fixture
def two_sandboxes(sandbox, tmp_path):
    """The shop sandbox plus a small T-SQL-style one (a WideWorldImporters stand-in)."""
    import sqlite3

    db = tmp_path / "wwi.db"
    conn = sqlite3.connect(db)
    conn.execute('CREATE TABLE "Invoices" (InvoiceID INTEGER, CustomerID INTEGER, InvoiceDate TEXT)')
    conn.executemany("INSERT INTO Invoices VALUES (?, ?, ?)",
                     [(1, 1, "2015-01-10"), (2, 1, "2015-04-02"), (3, 2, "2016-07-30"), (4, 2, "2016-12-31")])
    conn.execute('CREATE TABLE "Orders" (OrderID INTEGER)')  # the shop sandbox has an orders table too
    conn.commit()
    conn.close()
    wwi = SandboxConfig(database=db, system="wwi", dialect="tsql", max_rows=50, timeout_ms=2000)
    return [sandbox[0], wwi]


def test_tsql_date_parts_and_top_run_in_sqlite(two_sandboxes):
    db = SandboxDB(two_sandboxes[1].database, dialect="tsql")
    assert db.select("SELECT YEAR(InvoiceDate) y, COUNT(*) n FROM Sales.Invoices GROUP BY YEAR(InvoiceDate) ORDER BY y").rows \
        == [[2015, 2], [2016, 2]]
    assert db.select("SELECT DATEPART(quarter, InvoiceDate) q FROM [Sales].[Invoices] ORDER BY InvoiceID").rows \
        == [[1], [2], [3], [4]]
    assert db.select("SELECT TOP 1 InvoiceID FROM Sales.Invoices ORDER BY InvoiceDate DESC").rows == [[4]]
    assert db.select("SELECT EXTRACT(MONTH FROM InvoiceDate) FROM Invoices WHERE InvoiceID = 3").rows == [[7]]
    with pytest.raises(SandboxError) as exc:
        db.select("SELECT * INTO Copy FROM Sales.Invoices")  # T-SQL's SELECT INTO writes: refused
    assert exc.value.code == "unsafe_sql"


def test_data_sandbox_picks_the_database_that_holds_the_tables(two_sandboxes):
    from eai.mcp import data_sandbox

    srv = data_sandbox.build(two_sandboxes)
    first = call(srv, "list_tables").structured_content
    assert first["system"] == "shop" and first["other_systems"] == ["wwi"]
    assert call(srv, "list_tables", {"system": "wwi"}).structured_content["dialect"] == "tsql"
    rows = call(srv, "run_select", {"sql": "SELECT COUNT(*) FROM Sales.Invoices"}).structured_content
    assert rows["system"] == "wwi" and rows["rows"] == [[4]]  # no system given: the one holding Invoices
    assert error_of(call(srv, "run_select", {"sql": "SELECT COUNT(*) FROM orders"}))["code"] == "ambiguous_system"
    assert call(srv, "run_select", {"sql": "SELECT COUNT(*) FROM orders", "system": "wwi"}).structured_content["rows"] == [[0]]
    shop = call(srv, "run_select", {"sql": "SELECT COUNT(*) FROM customers"}).structured_content
    assert shop["system"] == "shop" and shop["rows"] == [[3]]
    assert call(srv, "describe_table", {"name": "Sales.Invoices"}).structured_content["system"] == "wwi"
    assert error_of(call(srv, "run_select", {"sql": "SELECT * FROM Invoices JOIN customers ON 1=1"}))["code"] == "not_found"
    assert error_of(call(srv, "list_tables", {"system": "nope"}))["code"] == "unknown_system"
    unclosed = {"sql": "SELECT id FROM customers WHERE full_name = 'O'Brien'"}
    assert error_of(call(srv, "run_select", unclosed))["code"] == "not_found"  # no table name can be read from it
    assert error_of(call(srv, "run_select", {**unclosed, "system": "shop"}))["code"] == "invalid_sql"
