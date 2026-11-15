"""The commerce sample exercises job, file, ETL, warehouse and shared Power BI lineage together."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from importlib.util import module_from_spec, spec_from_file_location

import httpx
import pytest
from fastapi.testclient import TestClient

from eai.api.main import create_app
from eai.config import PROJECT_ROOT, load_settings
from eai.connectors import FileContext, connector_for
from eai.ingest import run_ingest
from eai.retrieval.embed import HashEmbedder
from eai.runtime import build_runtime
from eai.sandbox import SandboxDB, build_sandbox

SYSTEM = "commerceops"
REPORT = "bi:workspace_report:30000000-0000-4000-8000-000000000002"
SOURCE_COLUMN = "data:column:commerceops.dbo.landing_orders.tax_cents"
JOB = "etl:job:commerceops/commerce warehouse load"


@pytest.fixture(scope="module")
def ops(mini_settings, tmp_path_factory):
    here = tmp_path_factory.mktemp("commerce")
    source = load_settings()
    box = replace(source.sandboxes()[SYSTEM], database=here / "warehouse.db")
    settings = replace(
        mini_settings, sources=[s for s in source.sources if s.system == SYSTEM], sandbox=box,
        graph_db_url="sqlite:///" + (here / "graph.db").as_posix(), index_dir=here / "index",
        auth=replace(mini_settings.auth, required=False),
    )
    summary = build_sandbox(box.database, box.scripts)
    assert summary.counts["landing_orders"] == 6 and summary.counts["fact_sales"] == 3
    report = run_ingest(settings, embedder=HashEmbedder())
    assert not report.errors, report.errors
    rt = build_runtime(settings, embedder=HashEmbedder(), llm=None, reranker=None)
    with TestClient(create_app(rt)) as client:
        yield client, settings, rt
    rt.graph.engine.dispose()


def test_link_shared_report_to_its_inputs_and_job(ops):
    client, _, _ = ops
    trace = client.get("/api/graph/trace", params={"id": REPORT}).json()
    nodes = {n["id"]: n for n in trace["nodes"]}
    assert not trace["truncated"]
    assert SOURCE_COLUMN in nodes and JOB in nodes
    for kind in ("m_step", "measure", "visual", "data_flow", "package", "schedule", "job_run", "python_function", "file"):
        assert any(n["kind"] == kind and n["passage_id"] for n in nodes.values()) or (
            kind == "file" and any(n["kind"] == kind for n in nodes.values())
        )
    edges = {(e["src"], e["dst"]): e for e in trace["edges"]}
    assert edges[("data:column:commerceops.dbo.staging_orders.tax_cents", SOURCE_COLUMN)]["confidence"] == "verified"
    assert client.get("/api/passage", params={"id": nodes[JOB]["passage_id"]}).status_code == 200


def test_column_change_reaches_both_workspaces_and_python_review(ops):
    client, _, _ = ops
    trace = client.get("/api/graph/trace", params={"id": SOURCE_COLUMN, "direction": "downstream"}).json()
    keys = {n["id"] for n in trace["nodes"]}
    assert REPORT in keys and "bi:workspace_report:30000000-0000-4000-8000-000000000001" in keys
    assert "data:column:commerceops.dbo.tax_review.included_tax_cents" in keys
    assert "bi:m_step:CommerceSales/Daily Sales/RenamedRevenue/amount_cents" in keys
    inventory = client.get("/api/graph/estate", params={"system": SYSTEM, "kind": "workspace"}).json()
    assert {n["name"] for n in inventory["nodes"]} == {"Commerce Operations", "Finance Review"}
    assert client.get("/api/graph/trace", params={"id": "missing"}).status_code == 404


def test_approved_metrics_use_exact_calculations_and_date_filters(ops):
    client, _, _ = ops
    assert {r["id"] for r in client.get("/api/data/metrics").json()["metrics"]} == {"net_revenue", "valid_orders"}
    result = client.post("/api/data/ask", json={"question": "What is net revenue?"}).json()
    assert result["status"] == "verified" and result["metric"]["id"] == "net_revenue"
    assert result["rows"] == [[32000]] and not result["calls"]
    filtered = client.post("/api/data/ask", json={"question": "Net revenue", "metric": "net_revenue", "system": SYSTEM,
                                                 "period_start": "2026-11-13", "period_end": "2026-11-13"}).json()
    assert filtered["rows"] == [[5000]] and date.fromisoformat("2026-11-13").isoformat() in filtered["sql"]
    unaudited = client.post("/api/data/ask", json={"question": "What is net revenue for Wholesale?", "system": SYSTEM}).json()
    assert unaudited["status"] == "error" and not unaudited["metric"]
    mismatch = client.post("/api/data/ask", json={"question": "Net revenue", "metric": "net_revenue",
                                                  "period_start": "2026-11-14", "period_end": "2026-11-13"})
    assert mismatch.status_code == 422


def test_runtime_quality_reports_distinguish_sample_history_from_live_sql(ops):
    client, _, _ = ops
    result = client.get("/api/data/quality", params={"system": SYSTEM}).json()
    assert {row["id"]: row["actual"] for row in result["checks"]} == {
        "missing_daily_orders": 1, "duplicate_orders": 1, "missing_refunds": 1, "missing_customers": 1, "clean_fact": 0,
    }
    assert result["freshness"][0]["status"] == "stale" and result["freshness"][0]["age_hours"] == 53
    assert result["runs"][0]["status"] == "failed" and result["runs"][0]["sample"] is True


def test_quality_checks_show_execution_time_report_impact_and_linked_notes(ops):
    client, _, _ = ops
    before = datetime.now(UTC)
    result = client.get("/api/data/quality", params={"system": SYSTEM}).json()
    assert before <= datetime.fromisoformat(result["checked_at"]) <= datetime.now(UTC)
    duplicate = next(row for row in result["checks"] if row["id"] == "duplicate_orders")
    assert duplicate["checked_at"] == result["checked_at"]
    assert {n["name"] for n in duplicate["impact"]["reports"]} == {"Commerce Sales", "Revenue Review"}
    assert not duplicate["impact"]["truncated"] and not duplicate["impact"]["unresolved_assets"]
    assert {note["kind"] for note in duplicate["knowledge"]} == {"runbook", "glossary"}
    for note in duplicate["knowledge"]:
        trace = client.get("/api/graph/trace", params={"id": note["id"]}).json()
        assert any(n["kind"] == "section" and n["path"] == note["document"] for n in trace["nodes"])


def test_estate_workspace_groups_keep_cross_workspace_shared_models(ops):
    client, _, _ = ops
    inventory = client.get("/api/graph/estate", params={"system": SYSTEM, "group_by": "workspace"}).json()
    workspaces = {w["name"]: w["id"] for w in inventory["workspaces"]}
    assert set(workspaces) == {"Commerce Operations", "Finance Review"}
    model = "bi:model:CommerceSales"
    for wid in workspaces.values():
        assert model in inventory["group_nodes"][wid]
    finance = client.get("/api/graph/estate", params={"workspace": workspaces["Finance Review"],
                                                     "group_by": "workspace"}).json()
    keys = {n["id"] for n in finance["nodes"]}
    assert set(finance["group_nodes"]) == {workspaces["Finance Review"]}
    assert model in keys and REPORT in keys
    assert "bi:workspace_report:30000000-0000-4000-8000-000000000001" not in keys
    assert client.get("/api/graph/estate", params={"workspace": model}).status_code == 422
    assert client.get("/api/graph/estate", params={"workspace": "absent"}).status_code == 404


def test_every_commerce_asset_and_trace_step_opens_actual_evidence(ops):
    client, _, rt = ops
    from eai.workspaces import estate_overview, operational_trace

    maps = [estate_overview(rt.graph), operational_trace(rt.graph, REPORT, "upstream"),
            operational_trace(rt.graph, SOURCE_COLUMN, "downstream")]
    for node in {n["id"]: n for result in maps for n in result["nodes"]}.values():
        assert node["evidence_id"], node["id"]
        response = client.get("/api/passage", params={"id": node["evidence_id"]})
        assert response.status_code == 200 and response.json()["text"], node["id"]
    for result in maps:
        for edge in result["edges"]:
            assert edge["evidence"] in rt.store.by_id, edge


def test_ssis_lookup_derived_fields_and_export_order_have_honest_lineage():
    path = PROJECT_ROOT / "tests" / "fixtures" / "commerce_lookup.dtsx"
    result = connector_for(path.name).parse(FileContext(source=SYSTEM, path=path.name, text=path.read_text()))
    mappings = {e.dst for e in result.edges if e.type == "maps_to" and e.src.endswith("review_sales.net_cents")}
    assert mappings == {f"data:column:commerceops.dbo.staging_orders.{c}" for c in ("gross_cents", "tax_cents", "refund_cents")}
    lookup = {e.dst for e in result.edges if e.type == "maps_to" and e.src.endswith("review_sales.segment")}
    assert lookup == {"data:column:commerceops.dbo.dim_customer.segment", "data:column:commerceops.dbo.staging_orders.customer_id"}
    assert not any(e.type == "maps_to" and e.src.endswith("unknown_cents") for e in result.edges)
    assert all(e.confidence == "possible" for e in result.edges if e.type == "maps_to")


def test_sandbox_rebuild_leaves_last_successful_database_on_failure(ops, tmp_path):
    _, settings, _ = ops
    dest = tmp_path / "copy.db"
    scripts = settings.sandbox.scripts
    build_sandbox(dest, scripts)
    assert SandboxDB(dest).select("SELECT COUNT(*) FROM fact_sales").rows == [[3]]
    broken = tmp_path / "not_replayable.sql"
    broken.write_text("INSERT INTO missing VALUES (1);", encoding="utf-8")
    with pytest.raises(ValueError, match="SQLite refused"):
        build_sandbox(dest, [*scripts, broken])
    assert SandboxDB(dest).select("SELECT COUNT(*) FROM fact_sales").rows == [[3]]
    assert not list(tmp_path.glob("*.building"))


def test_job_parser_handles_standard_script_arguments_and_inline_sql():
    path = "sqlagent/Jobs/a.sql"
    connector = connector_for(path)
    sql = """EXEC @ReturnCode = [msdb].[dbo].[sp_add_job]
        @job_name=N'O''Hare checks', @job_id=@jobId OUTPUT, @enabled=1;
    EXEC [msdb].[dbo].[sp_add_jobstep] @job_id=@jobId, @step_name=N'check',
        @database_name=N'CommerceOps', @command=N'SELECT * FROM [dbo].[fact_sales];';
    EXEC [msdb].[dbo].[sp_add_schedule] @schedule_name=N'shared',
        @name=N'Shared Tuesday', @freq_type=8, @freq_interval=4, @active_start_time=220000;
    EXEC [msdb].[dbo].[sp_attach_schedule] @job_id=@jobId, @schedule_name=N'Shared Tuesday';
    """
    result = connector.parse(FileContext(source=SYSTEM, path=path, text=sql))
    assert any(n.kind == "schedule" and n.props["cadence"] == "every 1 week(s) on Tue at 22:00" for n in result.nodes)
    assert any(e.type == "scheduled_by" for e in result.edges)
    assert any(e.type == "reads" and e.dst == "data:table:commerceops.dbo.fact_sales" for e in result.edges)


def test_powerbi_scan_is_scoped_and_exports_only_inventory_fields():
    spec = spec_from_file_location("powerbi_export", PROJECT_ROOT / "scripts" / "export_powerbi_metadata.py")
    exporter = module_from_spec(spec)
    spec.loader.exec_module(exporter)
    scope = "10000000-0000-4000-8000-000000000001"
    other = "10000000-0000-4000-8000-000000000002"
    requests = []

    def reply(request):
        requests.append(request)
        if request.url.path.endswith("getInfo"):
            return httpx.Response(202, json={"id": other})
        if "scanStatus" in request.url.path:
            return httpx.Response(200, json={"status": "Succeeded"})
        return httpx.Response(200, json={"workspaces": [{"id": scope, "name": "Demo", "users": ["excluded"]},
                                                        {"id": other, "name": "Excluded"}]})

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        output = exporter.scan_workspaces(client, [scope])
    assert [r.method for r in requests] == ["POST", "GET", "GET"]
    assert output == {"workspaces": [{"id": scope, "name": "Demo", "datasets": [], "reports": []}]}


@pytest.mark.parametrize("failure", ["forbidden", "failed", "timeout"])
def test_powerbi_scan_failure_never_becomes_a_successful_inventory(failure):
    spec = spec_from_file_location("powerbi_failures", PROJECT_ROOT / "scripts" / "export_powerbi_metadata.py")
    exporter = module_from_spec(spec)
    spec.loader.exec_module(exporter)
    scope = "10000000-0000-4000-8000-000000000001"

    def reply(request):
        if failure == "forbidden":
            return httpx.Response(403, json={"error": "Insufficient metadata-scanning permissions"})
        return httpx.Response(202, json={"id": scope}) if request.url.path.endswith("getInfo") else (
            httpx.Response(200, json={"status": "Failed"}))

    error = httpx.HTTPStatusError if failure == "forbidden" else TimeoutError if failure == "timeout" else RuntimeError
    with httpx.Client(transport=httpx.MockTransport(reply)) as client, pytest.raises(error):
        exporter.scan_workspaces(client, [scope], wait=0 if failure == "timeout" else 1, poll_interval=0)


def test_lineage_mcp_tool_keeps_citable_source_paths(ops):
    import asyncio

    from eai.agents.toolbox import Evidence, ToolBox
    from eai.mcp.servers import build_servers

    _, settings, rt = ops

    async def call():
        toolbox = await ToolBox(build_servers(settings, rt)).load()
        evidence = Evidence(lookup=rt.store.by_id.get)
        outcome = await toolbox.call("impact_analyst", "trace_lineage", {"id": REPORT, "limit": 80})
        assert outcome.ok and not outcome.data["truncated"]
        toolbox.cite(outcome, evidence, "impact_analyst")
        assert any(n["id"] == JOB and n.get("cite") for n in outcome.data["nodes"])
        assert all(p["text"] and p["path"] for p in evidence.items.values())
        return outcome

    assert asyncio.run(call()).tool == "trace_lineage"


@pytest.mark.parametrize("mutation", [
    "df.rename(columns={'tax': 'changed'}, inplace=True)",
    "df['tax'] = 0",
])
def test_python_mutations_cannot_claim_unmodified_column_lineage(mutation):
    code = ("import pandas as pd\n"
            "df = pd.read_sql_query('SELECT tax FROM dbo.sales', con)\n"
            f"{mutation}\n"
            "df.to_sql('review', con, schema='dbo')\n")
    result = connector_for("extract.py").parse(FileContext(
        source="ops", path="extract.py", text=code, sql_dialect="tsql", database="CommerceOps"))
    assert any(e.type == "reads" and e.dst == "data:column:commerceops.dbo.sales.tax" for e in result.edges)
    assert not any(e.type == "maps_to" for e in result.edges)


def test_python_connections_resolve_each_dialect_and_never_connect():
    code = """import psycopg2
import pyodbc
SQL = "SELECT secret FROM dbo.wrong"
def copy(SQL):
    with pyodbc.connect("SERVER=example.test;DATABASE=CommerceOps;PWD=hidden-credential") as sql:
        df = pandas.read_sql_query("SELECT s.tax FROM dbo.sales s", sql)
    with psycopg2.connect(dbname="reporting") as postgres:
        df.to_sql("review", postgres, schema="analytics", index=False)
    cursor.execute(SQL)
"""
    result = connector_for("copy.py").parse(FileContext(source="ops", path="copy.py", text=code))
    assert any(e.dst == "data:column:commerceops.dbo.sales.tax" for e in result.edges)
    assert any(e.dst == "data:table:reporting.analytics.review" and e.type == "writes" for e in result.edges)
    assert not any("wrong" in e.dst for e in result.edges)
    assert any(n.kind == "unresolved_source" for n in result.nodes)
    assert all("credential" not in n.name for n in result.nodes)


def test_unseen_job_id_does_not_attach_steps_to_a_different_job():
    text = """EXEC sp_add_job @job_name=N'Visible', @job_id=@ID OUTPUT;
EXEC sp_add_jobstep @job_id=@Unseen, @step_name=N'Secret step', @command=N'SELECT * FROM hidden';
"""
    result = connector_for("visible.job.sql").parse(FileContext(source="ops", path="visible.job.sql", text=text))
    assert not any(n.kind == "job_step" for n in result.nodes)


def test_legacy_powerbi_imported_workspace_and_shared_connections_are_indexed():
    import json

    for artifacts, mode in [([], "imported"), ([{"DatasetId": "20000000-0000-4000-8000-000000000001"}], "live")]:
        path = "Finance/Sales/src/Connections.json"
        result = connector_for(path).parse(FileContext(source="ops", path=path, text=json.dumps({"RemoteArtifacts": artifacts})))
        report = next(n for n in result.nodes if n.kind == "workspace_report")
        assert report.name == "Sales" and report.props["workspace"] == "Finance" and report.props["connection"] == mode
        assert all(e.evidence for e in result.edges)


def test_exported_sql_agent_snapshot_roundtrips_into_the_connectors(monkeypatch):
    spec = spec_from_file_location("sql_agent_export", PROJECT_ROOT / "scripts" / "export_sql_agent_metadata.py")
    exporter = module_from_spec(spec)
    spec.loader.exec_module(exporter)
    job_id = "20000000-0000-4000-8000-000000000001"

    def rows(_, statement, args):
        if statement == exporter.STEPS:
            return [{"step_id": 1, "step_name": "Load", "subsystem": "TSQL", "command": "SELECT * FROM dbo.fact_sales",
                     "database_name": "CommerceOps", "on_success_action": 1, "on_fail_action": 2}]
        if statement == exporter.SCHEDULES:
            return [{"name": "Daily", "enabled": 1, "freq_type": 4, "freq_interval": 1, "active_start_time": 23000}]
        if statement == exporter.HISTORY:
            return [{"run_status": 1, "run_date": 20261114, "run_time": 230000, "run_duration": 15000}]
        assert args == ("Orders",)
        return [{"job_id": job_id, "name": "Orders", "enabled": 1, "description": "Order warehouse load"}]

    monkeypatch.setattr(exporter, "query", rows)
    sql, history = exporter.snapshot(None, ["Orders"], "ops", "Asia/Kolkata")
    result = connector_for("jobs.job.sql").parse(FileContext(source="ops", path="jobs.job.sql", text=sql))
    assert any(e.dst == "data:table:commerceops.dbo.fact_sales" for e in result.edges)
    assert history["runs"][0]["finished_at"] == "2026-11-14T19:20:00+00:00"
    assert history["sample_history"] is False and history["freshness"]
