"""SQL Server projects (T-SQL), SSIS packages, and lineage from an OLTP database through ETL into a
warehouse and a Power BI model. The fixture mirrors the shape of Microsoft's WideWorldImporters sample."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from eai.config import load_settings
from eai.connectors.base import FileContext
from eai.connectors.sql import SqlConnector, split_statements
from eai.connectors.ssis import SsisConnector, parse_xml
from eai.connectors.tsql import module_header, qualify, scan
from eai.graph import GraphStore, build_graph
from eai.ingest.pipeline import collect

ETL = Path(__file__).parent / "fixtures" / "etl"
OLTP, DW = "wideworldimporters", "wideworldimportersdw"


def _text(rel: str) -> str:
    return (ETL / rel).read_text(encoding="utf-8")


def _sql(rel: str, database: str):
    root, _, path = rel.partition("/")
    ctx = FileContext(source=root, path=path, text=_text(rel), commit="abc1234", sql_dialect="tsql",
                      database=database, root=ETL / root)
    return SqlConnector().parse(ctx)


# ------------------------------------------------------------------ T-SQL

def test_tsql_batches_split_on_go_and_keep_procedures_whole():
    stmts = split_statements(_text("oltp/Application/Tables/Cities.sql"), "tsql")
    assert [s[1:] for s in stmts] == [(1, 6), (8, 8), (10, 10), (12, 12)]
    proc = split_statements(_text("oltp/Integration/Stored Procedures/GetCityUpdates.sql"), "tsql")
    assert len(proc) == 1 and proc[0][1:] == (1, 27)  # the body's ';' do not split it
    assert module_header(proc[0][0]) == ("procedure", "Integration.GetCityUpdates")


def test_token_scan_reads_writes_and_skips_what_is_not_a_table():
    s = scan(_text("dw/Integration/Stored Procedures/MigrateStagedCityData.sql"))
    assert s.reads == {"integration.city_staging", "dimension.city"}  # CTE RowsToCloseOff is not a table
    assert s.writes == {"dimension.city"}  # UPDATE c resolves the alias to Dimension.City
    s = scan(_text("oltp/Integration/Stored Procedures/GetCityUpdates.sql"))
    assert s.reads == {"application.cities"}  # not the cursor, not #CityChanges, not the comment
    assert s.writes == set()
    s = scan("EXEC @rc = dbo.DoIt; EXECUTE AS OWNER; EXEC sp_executesql @s; SELECT Sales.Price(1) FROM x..y")
    assert s.calls == {"dbo.doit"} and s.functions == {"sales.price"} and s.reads == {"x.dbo.y"}


def test_qualify_names():
    assert qualify("Cities", "WWI", "tsql") == "wwi.dbo.cities"
    assert qualify("Sales.Orders", "WWI", "tsql") == "wwi.sales.orders"
    assert qualify("srv.db.s.t", None, "tsql") == "db.s.t"
    assert qualify("owners") == "owners"  # Postgres sources without a database stay as written


def test_tsql_table_storage_options_and_descriptions():
    r = _sql("oltp/Application/Tables/Cities.sql", "WideWorldImporters")
    table = next(n for n in r.nodes if n.kind == "table")
    assert table.id == f"data:table:{OLTP}.application.cities"
    assert table.props["columns"] == ["cityid", "cityname", "population"]  # MASKED column still read
    p = next(p for p in r.passages if p.kind == "table")
    assert "Description: Cities that customers and suppliers are located in" in p.text
    assert "- CityName: Formal name of the city" in p.text  # names as written, so "city name" matches
    assert p.text.startswith("SQL TABLE Application.Cities (wideworldimporters.application.cities)")
    assert (p.start_line, p.end_line) == (1, 12)  # the passage covers the descriptions it quotes

    sale = _sql("dw/Fact/Tables/Sale.sql", "WideWorldImportersDW")  # partition scheme + inline columnstore
    assert {n.name for n in sale.nodes if n.kind == "column"} >= {f"{DW}.fact.sale.city key"}
    assert (f"data:table:{DW}.fact.sale", f"data:table:{DW}.dimension.city") in \
        {(e.src, e.dst) for e in sale.edges if e.type == "references"}


def test_tsql_procedure_edges():
    r = _sql("dw/Integration/Stored Procedures/MigrateStagedCityData.sql", "WideWorldImportersDW")
    rid = f"data:procedure:{DW}.integration.migratestagedcitydata"
    edges = {(e.type, e.dst) for e in r.edges if e.src == rid}
    assert edges == {("writes", f"data:table:{DW}.dimension.city"),
                     ("reads", f"data:table:{DW}.integration.city_staging")}


# ------------------------------------------------------------------ SSIS

def _package():
    ctx = FileContext(source="etl", path="DailyLoad.dtsx", text=_text("ssis/DailyLoad.dtsx"), commit="abc1234",
                      root=ETL / "ssis")
    return SsisConnector().parse(ctx)


def test_ssis_package_tasks_connections_and_edges():
    r = _package()
    kinds = {n.name: n.kind for n in r.nodes}
    assert kinds["DailyLoad"] == "package"
    assert kinds["Load City Dimension"] == "container"
    assert kinds["Load City Dimension > Extract City Data to Staging"] == "data_flow"
    flow = "etl:data_flow:etl/DailyLoad/Load City Dimension/Extract City Data to Staging"
    edges = {(e.src, e.type, e.dst) for e in r.edges}
    # source runs a procedure in the OLTP database (project .conmgr); destination is in the DW (package connection)
    assert (flow, "reads", f"data:procedure:{OLTP}.integration.getcityupdates") in edges
    assert (flow, "writes", f"data:table:{DW}.integration.city_staging") in edges
    assert not any("thisone" in e.dst for e in r.edges)  # nested column properties are not component SQL
    migrate = "etl:sql_task:etl/DailyLoad/Load City Dimension/Migrate Staged City Data"
    truncate = "etl:sql_task:etl/DailyLoad/Load City Dimension/Truncate City_Staging"
    assert (migrate, "calls", f"data:procedure:{DW}.integration.migratestagedcitydata") in edges
    assert (truncate, "writes", f"data:table:{DW}.integration.city_staging") in edges
    assert (truncate, "precedes", flow) in edges


def test_ssis_passages_follow_execution_order_and_cite_lines():
    r = _package()
    container = next(p for p in r.passages if p.kind == "container")
    steps = [line for line in container.text.splitlines() if line[:2] in ("1.", "2.", "3.")]
    assert [s.split(" (")[0] for s in steps] == ["1. Truncate City_Staging", "2. Extract City Data to Staging",
                                                 "3. Migrate Staged City Data"]
    flow = next(p for p in r.passages if p.kind == "data_flow")
    lines = _text("ssis/DailyLoad.dtsx").splitlines()
    assert 'DTS:refId="Package\\Load City Dimension\\Extract City Data to Staging"' in lines[flow.start_line]
    assert "Columns: WWI City ID, CityName -> City" in flow.text
    assert "Reads the result of: wideworldimporters.integration.getcityupdates" in flow.text


def test_ssis_parser_refuses_dtds():
    with pytest.raises(ValueError):
        parse_xml('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>')


# ------------------------------------------------------------------ lineage across the estate

@pytest.fixture(scope="module")
def etl_graph(tmp_path_factory):
    root = tmp_path_factory.mktemp("etl")
    cfg = {
        "version": 1,
        "paths": {"data_dir": str(root), "index_dir": str(root / "index"),
                  "graph_db": f"sqlite:///{(root / 'graph.db').as_posix()}"},
        "sources": [
            {"name": "oltp", "path": str(ETL / "oltp"), "include": ["**/*.sql"], "sql_dialect": "tsql",
             "database": "WideWorldImporters"},
            {"name": "dw", "path": str(ETL / "dw"), "include": ["**/*.sql"], "sql_dialect": "tsql",
             "database": "WideWorldImportersDW"},
            {"name": "etl", "path": str(ETL / "ssis"), "include": ["**/*.dtsx"]},
            {"name": "bi", "path": str(ETL / "powerbi"), "include": ["**/*.tmdl"]},
        ],
    }
    path = root / "settings.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    settings = load_settings(path)
    raw, report = collect(settings)
    assert not report.errors
    store = GraphStore(settings.graph_db_url)
    store.replace_all(*build_graph(raw.nodes, raw.edges, raw.facts))
    return store


def test_impact_follows_data_from_oltp_through_ssis_into_power_bi(etl_graph):
    items = {i["id"]: i for i in etl_graph.impact(f"data:table:{OLTP}.application.cities", data_lineage=True)}
    proc = items[f"data:procedure:{OLTP}.integration.getcityupdates"]
    assert proc["effect"] == "schema" and proc["confidence"] == "verified"
    flow = items["etl:data_flow:etl/DailyLoad/Load City Dimension/Extract City Data to Staging"]
    assert flow["effect"] == "schema"  # it reads the procedure's result set, so it can break
    dim = items[f"data:table:{DW}.dimension.city"]
    assert dim["effect"] == "data"
    assert [s["type"] for s in dim["via"]] == ["reads", "reads", "writes", "reads", "writes"]
    assert items["bi:table:Sales/City Sales"]["effect"] == "data"
    assert "bi:measure:Sales/City Sales.Cities Sold To" in items
    # rows changing in the warehouse do not reach other writers of those tables, nor foreign keys
    assert "etl:sql_task:etl/DailyLoad/Load City Dimension/Truncate City_Staging" not in items
    assert f"data:table:{DW}.fact.sale" not in items


def test_without_data_lineage_impact_lists_only_what_may_break(etl_graph):
    items = {i["id"]: i for i in etl_graph.impact(f"data:table:{OLTP}.application.cities")}
    assert f"data:procedure:{OLTP}.integration.getcityupdates" in items  # reads the table: may break
    assert all(i["effect"] == "schema" for i in items.values())
    assert f"data:table:{DW}.dimension.city" not in items  # its rows change, but nothing in it breaks


def test_dependencies_walk_upstream_through_writers(etl_graph):
    deps = {i["id"] for i in etl_graph.dependencies(f"data:table:{DW}.dimension.city")}
    assert {f"data:procedure:{DW}.integration.migratestagedcitydata", f"data:table:{DW}.integration.city_staging",
            "etl:data_flow:etl/DailyLoad/Load City Dimension/Extract City Data to Staging",
            f"data:procedure:{OLTP}.integration.getcityupdates", f"data:table:{OLTP}.application.cities"} <= deps


def test_schema_change_to_a_warehouse_table_reaches_its_foreign_keys_once(etl_graph):
    items = {i["id"]: i for i in etl_graph.impact(f"data:table:{DW}.dimension.city")}
    assert items[f"data:table:{DW}.fact.sale"]["effect"] == "schema"
    # the load procedure writes the table, so its body must change; the SSIS task that runs it calls the same
    # procedure with the same parameters afterwards, so it needs no change (Phase 4: callers of a routine
    # whose body changes are not affected)
    assert f"data:procedure:{DW}.integration.migratestagedcitydata" in items
    assert "etl:sql_task:etl/DailyLoad/Load City Dimension/Migrate Staged City Data" not in items


def test_column_impact_includes_table_level_readers_as_possible(etl_graph):
    # procedures and SSIS steps are linked to tables, not columns: asking about one column must not hide them
    items = {i["id"]: i for i in etl_graph.impact(f"data:column:{OLTP}.application.cities.cityname", data_lineage=True)}
    proc = items[f"data:procedure:{OLTP}.integration.getcityupdates"]
    assert proc["confidence"] == "possible" and proc["effect"] == "schema"
    assert items[f"data:table:{DW}.dimension.city"]["confidence"] == "possible"


def test_column_impact_skips_objects_known_to_use_other_columns(indexed):
    settings, _ = indexed
    items = {i["id"] for i in GraphStore(settings.graph_db_url).impact("data:column:customers.phone")}
    assert "data:view:reporting.v_customer_phones" in items
    # this view reads customers, but its column lineage shows it never reads phone
    assert "data:view:reporting.v_order_totals" not in items
