"""DAX compilation and the normal API path against a small indexed model."""

import sqlite3
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from eai.api.main import create_app
from eai.config import SandboxConfig, SourceConfig
from eai.data_answers import DataAnswerService
from eai.ingest import run_ingest
from eai.powerbi_dax import DaxError, compute, measures, parse_dax
from eai.retrieval.embed import HashEmbedder
from eai.runtime import build_runtime


@pytest.fixture
def datamodel(mini_settings, tmp_path):
    root = tmp_path / "model"
    tmdl = root / "Retail.SemanticModel" / "definition"
    tmdl.mkdir(parents=True)
    (root / "schema.sql").write_text(
        "CREATE TABLE orders (id INT, date_key DATE, region_id INT, total REAL, status TEXT, returned INT);"
        "CREATE TABLE regions (region_id INT PRIMARY KEY, region_name TEXT);", encoding="utf-8")
    (tmdl / "Orders.tmdl").write_text('''table Orders

    measure 'Sales Total' = SUM(Orders[total])
        formatString: 0.00
    measure 'Order Count' = DISTINCTCOUNT(Orders[id])
    measure 'Shipped Count' = CALCULATE([Order Count], Orders[status] = "Shipped")
    measure 'Empty Count' = CALCULATE(COUNTROWS(Orders), Orders[status] = "Not recorded")
    measure 'Mean Totals' = AVERAGEX(VALUES(Orders[date_key]), [Sales Total])
    measure 'Unsupported Sales' = SUMX(Orders, Orders[total])
    measure 'Large Line Count' = CALCULATE(COUNTROWS(Orders), Orders[total] > 25)

    column id
        dataType: int64
        sourceColumn: id
    column date_key
        dataType: dateTime
        sourceColumn: date_key
    column region_id
        dataType: int64
        sourceColumn: region_id
    column total
        dataType: double
        sourceColumn: total
    column status
        dataType: string
        sourceColumn: status
    partition Orders = m
        mode: import
        source =
            let
                Source = PostgreSQL.Database("localhost", "retail"),
                Data = Source{[Schema="public",Item="orders"]}[Data]
            in
                Data
''', encoding="utf-8")
    (tmdl / "Regions.tmdl").write_text('''table Regions
    column region_id
        dataType: int64
        sourceColumn: region_id
    column region_name
        dataType: string
        sourceColumn: region_name
    partition Regions = m
        mode: import
        source =
            let
                Source = PostgreSQL.Database("localhost", "retail"),
                Data = Source{[Schema="public",Item="regions"]}[Data]
            in
                Data
''', encoding="utf-8")
    (tmdl / "relationships.tmdl").write_text('''relationship sales_region
    fromColumn: Orders.region_id
    toColumn: Regions.region_id
''', encoding="utf-8")
    db = tmp_path / "retail.db"
    with sqlite3.connect(db) as conn:
        conn.executescript((root / "schema.sql").read_text(encoding="utf-8"))
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?)", [
            (1, "2024-11-01", 1, 20, "Shipped", 0), (1, "2024-11-01", 1, 30, "Shipped", 0),
            (2, "2024-11-30", 2, 80, "Ordered", 1), (3, "2024-12-01", 1, 40, "Ordered", 0),
        ])
        conn.executemany("INSERT INTO regions VALUES (?, ?)", [(1, "Harbour"), (2, "Upland")])
    settings = replace(mini_settings, data_dir=tmp_path / "data", index_dir=tmp_path / "index",
                       graph_db_url=f"sqlite:///{(tmp_path / 'graph.db').as_posix()}",
                       sources=[SourceConfig("retail", root, ["**/*.sql", "**/*.tmdl"], system="retail")],
                       sandbox=SandboxConfig(database=db, system="retail"))
    report = run_ingest(settings, embedder=HashEmbedder())
    assert not report.errors
    rt = build_runtime(settings)
    yield rt
    rt.close()


def test_measure_context_and_blank(datamodel):
    svc = DataAnswerService(datamodel.settings, graph=datamodel.graph)
    listed = {m.name: m for m in measures(datamodel.graph, datamodel.settings)}
    assert compute(svc, listed["Order Count"])["rows"] == [[3]]
    assert compute(svc, listed["Empty Count"])["rows"] == [[None]]
    assert compute(svc, listed["Mean Totals"])["value"] == pytest.approx(170 / 3)
    total = compute(svc, listed["Sales Total"], "Calculate Sales Total for Harbour in November 2024.")
    assert total["value"] == 50 and "EXISTS" in total["sql"]
    count = compute(svc, listed["Shipped Count"], filters={"orders.status": "Ordered"})
    assert count["rows"] == [[1]]  # CALCULATE replaces the outer filter on the same column.
    wrong = compute(svc, listed["Sales Total"], "Calculate Sales Total for an unknown region.")
    assert wrong["status"] == "refused" and "slicer" in wrong["reason"]
    assert "SUMX" in compute(svc, listed["Unsupported Sales"])["reason"]
    with pytest.raises(DaxError):
        parse_dax("COUNTROWS(Orders); anything")


def test_measure_api_and_chat(datamodel):
    with TestClient(create_app(datamodel)) as client:
        payload = {"system": "retail", "model": "Retail", "measure": "Sales Total"}
        result = client.post("/api/powerbi/measure", json=payload)
        assert result.status_code == 200 and result.json()["value"] == 170
        assert "SUM(Orders[total])" == result.json()["dax"]
        answer = client.post("/api/chat", json={"query": "Compute the Power BI measure Sales Total.",
                                                "systems": ["retail"]})
        assert answer.status_code == 200 and "event: done" in answer.text
        assert "powerbi_measure" in answer.text and "[S1]" in answer.text



def test_measure_chat_leaves_definitions_and_multiple_figures_to_existing_routes(datamodel):
    from eai.powerbi_dax import measure_chat

    definition = "For the Power BI Shipped Count, what is the definition of its denominator?"
    multiple = "What was the Sales Total and how many orders were in Shipped Count?"
    assert measure_chat(datamodel, definition, ["retail"]) is None
    assert measure_chat(datamodel, multiple, ["retail"]) is None
    paraphrased = "How many shipments were there and what was Sales Total?"
    assert measure_chat(datamodel, paraphrased, ["retail"]) is None
    choice = measure_chat(datamodel, "Compute DAX for Sales Total and Shipped Count.", ["retail"])
    assert "one Power BI measure at a time" in choice.text
    result = measure_chat(datamodel, "What is Sales Total for Harbour in November 2024?", ["retail"])
    assert result.data["value"] == 50


def test_sql_review_repairs_only_source_backed_changes(datamodel):
    from eai.sql_review import review

    result = review(datamodel, "retail",
                    "SELECT COUNT(*) FROM orders WHERE date_key >= '2024-11-01' AND date_key < '2024-11-30'",
                    "Does this match the Shipped Count measure for the whole month?")
    assert result["original"]["rows"] == [[2]]
    assert result["corrected"]["rows"] == [[1]]
    assert result["original_minus_corrected"] == 1
    assert {f["rule"] for f in result["findings"]} == {"count_grain", "missing_filter", "month_end"}
    assert any("tmdl" in item for item in result["evidence"])


def test_sql_review_fanout_and_refused_statements(datamodel):
    from eai.sql_review import review

    result = review(datamodel, "retail", "SELECT COUNT(*) FROM orders a JOIN orders b ON a.id = b.id", "Check the join.")
    assert {f["rule"] for f in result["findings"]} == {"fanout", "redundant_join"}
    assert result["original"]["rows"] == [[6]]
    assert result["corrected"]["rows"] == [[4]]
    original = datamodel.settings.sandbox.database.read_bytes()
    with TestClient(create_app(datamodel)) as client:
        for proposal in ("SELECT missing FROM orders", "DELETE FROM orders", "SELECT * FROM orders; DELETE FROM orders",
                         "SELECT id FROM orders WHERE note = 'O'Brien'"):
            response = client.post("/api/sql/review", json={"system": "retail", "sql": proposal})
            assert response.status_code == 200 and response.json()["original"]["status"] == "refused"
        response = client.post("/api/chat", json={
            "systems": ["retail"], "query": "Review my SQL.\\n```sql\\nSELECT missing FROM orders\\n```".replace("\\n", "\n"),
        })
        assert "sql_review" in response.text and "Unknown or ambiguous column" in response.text
    assert datamodel.settings.sandbox.database.read_bytes() == original



def test_reconciliation_compares_embedded_rows_and_sql(datamodel):
    from test_powerbi_review import embedded

    from eai.powerbi_dax import measures
    from eai.powerbi_reconcile import reconcile

    item = next(m for m in measures(datamodel.graph, datamodel.settings) if m.name == "Sales Total")
    graph = datamodel.graph.graph
    table_id = next(n for n, d in graph.nodes(data=True) if d.get("layer") == "bi" and d.get("name") == "Orders")
    relation = next(dst for _, dst, edge in graph.out_edges(table_id, data=True) if edge["type"] == "reads")
    graph.remove_edges_from([(table_id, relation)])
    graph.add_edge(table_id, relation, type="snapshot_of", confidence="possible", evidence=item.evidence)
    table = graph.nodes[table_id]
    path = datamodel.settings.source(table["source"]).path / table["path"]
    path.write_text(embedded(b"id,total\n1,20\n1,30\n2,80\n3,40\n"), encoding="utf-8")

    matched = reconcile(datamodel, item)
    assert matched["status"] == "match", matched
    assert matched["snapshot_value"] == matched["sql_value"] == 170
    path.write_text(embedded(b"id,total\n1,20\n1,30\n2,80\n3,39\n"), encoding="utf-8")
    mismatch = reconcile(datamodel, item)
    assert mismatch["status"] == "mismatch" and mismatch["difference"] == -1

    with TestClient(create_app(datamodel)) as client:
        res = client.post("/api/powerbi/reconcile", json={"system": "retail", "model": "Retail", "measure": "Sales Total"})
        assert res.status_code == 200 and res.json()["snapshot_value"] == 169
        # the BI workspace lists measures in brackets; that spelling works too
        bracketed = client.post("/api/powerbi/reconcile", json={"system": "retail", "model": "Retail",
                                                                  "measure": "[Sales Total]"})
        assert bracketed.status_code == 200 and bracketed.json()["snapshot_value"] == 169
        res = client.post("/api/chat", json={"query": "Reconcile Sales Total against SQL and check the embedded model.",
                                            "systems": ["retail"]})
        assert "powerbi_reconcile" in res.text and "Mismatch" in res.text


def test_sql_review_compares_the_measures_aggregate_and_any_filter_operator(datamodel):
    from eai.sql_review import review

    summed = review(datamodel, "retail", "SELECT COUNT(*) FROM orders", "Does this give the Sales Total measure?")
    assert [f["rule"] for f in summed["findings"]] == ["measure_aggregate"]
    assert summed["original"]["rows"] == [[4]] and summed["corrected"]["rows"] == [[170.0]]
    larger = review(datamodel, "retail", "SELECT COUNT(*) FROM orders", "Is this the Large Line Count measure?")
    assert [f["rule"] for f in larger["findings"]] == ["missing_filter"]
    assert larger["corrected"]["rows"] == [[3]] and "total > 25" in larger["findings"][0]["message"]


def test_sql_review_applies_a_flag_the_question_names(datamodel):
    from eai.sql_review import review

    returned = review(datamodel, "retail", "SELECT COUNT(*) FROM orders", "Is this right for the number of returned rows?")
    assert [f["rule"] for f in returned["findings"]] == ["missing_filter"]
    assert returned["corrected"]["rows"] == [[1]]
    kept = review(datamodel, "retail", "SELECT COUNT(*) FROM orders", "Is this right for the not returned rows?")
    assert kept["corrected"]["rows"] == [[3]]
    plain = review(datamodel, "retail", "SELECT COUNT(*) FROM orders", "Is this the right row count?")
    assert not plain["findings"] and plain["corrected"] is None
