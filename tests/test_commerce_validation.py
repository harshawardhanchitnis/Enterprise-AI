"""Independent expected outcomes for synthetic accounting and parser edge cases."""

import json
import sqlite3
from datetime import date

import pytest

from eai.config import PROJECT_ROOT
from eai.connectors import FileContext, connector_for
from eai.operations import Catalogue, metric_sql
from eai.sandbox import SandboxDB

ROOT = PROJECT_ROOT / "demo-estate" / "commerce"
CASES = json.loads((PROJECT_ROOT / "tests/fixtures/commerce_cases.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_warehouse_and_business_metric_match_reviewable_expected_cases(case, tmp_path):
    path = tmp_path / "case.db"
    with sqlite3.connect(path) as db:
        db.executescript((ROOT / "warehouse/00_schema.sql").read_text())
        db.execute("INSERT INTO dim_customer VALUES (1, 'Retail'), (2, 'Wholesale')")
        db.executemany("INSERT INTO landing_orders VALUES (?, ?, ?, ?, ?, ?, ?)", case["rows"])
        db.executescript((ROOT / "warehouse/02_load.sql").read_text())
        db.executescript((ROOT / "warehouse/03_reporting_view.sql").read_text())
        assert [r[0] for r in db.execute("SELECT order_id FROM fact_sales ORDER BY order_id")] == case["orders"]
        assert db.execute("SELECT COALESCE(SUM(order_count), 0) FROM v_daily_sales").fetchone()[0] == len(case["orders"])
    metric = Catalogue.model_validate_json((ROOT / "retail.operations.json").read_text()).metrics["net_revenue"]
    assert SandboxDB(path).select(metric_sql(metric)).rows == [[case["net"]]]
    assert SandboxDB(path).select(metric_sql(metric, date(2027, 1, 1), date(2027, 1, 2))).rows == [[0]]


def test_python_join_rename_and_runtime_destination_keep_provenance_without_execution():
    code = '''import pandas as pd
import pyodbc
import psycopg2
import requests
class Extract:
    """Approved example of a cross-database extract."""
    def run(self, destination, sql):
        """Transform tax-inclusive values without importing this script."""
        source = pyodbc.connect("SERVER=example.test;DATABASE=CommerceOps")
        target = psycopg2.connect(dbname="reporting")
        sales = pd.read_sql_query("SELECT s.order_id, s.gross_cents - s.tax_cents - s.refund_cents AS net FROM dbo.sales AS s JOIN dbo.customers AS c ON s.customer_id = c.customer_id", source)
        sales = sales.rename(columns={"net": "amount_cents"})
        sales.to_sql("net_sales", target, schema="analytics", index=False)
        sales.to_sql(destination, target, index=False)
        pd.read_sql_query(sql, source)
        requests.get("https://example.test/orders?token=discard-me")
raise RuntimeError("Indexing must never execute this script")
'''
    result = connector_for("extract.py").parse(FileContext(source="ops", path="extract.py", text=code))
    mappings = [e for e in result.edges if e.type == "maps_to" and e.src.endswith("net_sales.amount_cents")]
    assert {e.dst for e in mappings} == {f"data:column:commerceops.dbo.sales.{c}" for c in ("gross_cents", "tax_cents", "refund_cents")}
    assert all(e.confidence == "possible" for e in mappings)
    assert {"python_class", "python_function", "external_endpoint", "unresolved_source"} <= {n.kind for n in result.nodes}
    unresolved = {n.id for n in result.nodes if n.kind == "unresolved_source"}
    assert len(unresolved) >= 2 and all(e.confidence == "possible" for e in result.edges if e.dst in unresolved)
    assert all("discard-me" not in n.name for n in result.nodes)


def test_powershell_indexing_preserves_help_parameters_and_long_source_without_running_it():
    text = "<# File arrival check #>\nparam([string]$InputPath)\n" + "# more evidence\n" * 90 + 'throw "Never execute during indexing"'
    result = connector_for("arrival.PS1").parse(FileContext(source="ops", path="arrival.PS1", text=text))
    assert len(result.passages) == 2
    assert "param([string]$InputPath)" in result.passages[0].text
    assert 'throw "Never execute during indexing"' in result.passages[-1].text
    assert result.passages[-1].end_line == len(text.splitlines())
    assert all(e.evidence in {p.id for p in result.passages} for e in result.edges)
