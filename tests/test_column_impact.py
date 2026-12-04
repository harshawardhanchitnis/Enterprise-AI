"""Proposed column changes use the indexed graph and leave the data untouched."""

from fastapi.testclient import TestClient

from eai.api.main import create_app
from eai.column_impact import check
from eai.runtime import build_runtime


def test_column_impact_reaches_report_fields_and_page(indexed):
    settings, _ = indexed
    rt = build_runtime(settings)
    with TestClient(create_app(rt)) as client:
        response = client.post("/api/graph/column-impact", json={"proposal": "ALTER TABLE customers DROP COLUMN phone"})
        assert response.status_code == 200
        result = response.json()
        assert len(result["changes"]) == 1, result
        assert "inspected as text only" in result["messages"][0]
        change = result["changes"][0]
        assert change["column"] == "customers.phone"
        items = change["items"]
        assert any(i["name"] == "reporting.v_customer_phones.phone" for i in items)
        assert any(i["kind"] == "measure" and "Missing Phones" in i["name"] for i in items)
        assert any(i["kind"] == "page" and "Contacts" in i["name"] for i in items)
        assert any(i["kind"] == "visual" and i["file"].endswith("visual.json") and i["line"] == 1 for i in items)
        assert all(i["evidence"] and i["confidence"] in {"possible", "verified"} for i in items)
        unclosed = client.post("/api/graph/column-impact",
                               json={"proposal": "ALTER TABLE customers ADD COLUMN note TEXT DEFAULT 'x"})
        assert unclosed.status_code == 200 and not unclosed.json()["changes"] and unclosed.json()["messages"]
        chat = client.post("/api/chat", json={"query": "What breaks if I drop reporting.v_customer_phones.phone?"})
        assert "column_impact" in chat.text and "Contacts" in chat.text and "[S1]" in chat.text


def test_view_diff_resolves_changed_outputs(indexed):
    settings, _ = indexed
    rt = build_runtime(settings)
    try:
        result = check(rt, """CREATE OR ALTER VIEW reporting.v_customer_phones AS
SELECT c.full_name, COALESCE(c.phone, '') AS phone FROM customers c""", None)
        assert [v["column"] for v in result["changes"]] == ["reporting.v_customer_phones.phone"], result
        assert not check(rt, "ALTER TABLE customers ADD COLUMN note TEXT", None)["changes"]
    finally:
        rt.close()



def test_stored_sql_with_an_unclosed_quote_is_not_a_reference():
    from eai.column_impact import parsed_statement_reference

    assert not parsed_statement_reference("SELECT phone FROM customers WHERE full_name = 'O'Brien'", ("customers",), "phone")


def test_dictionary_entries_are_kept_only_for_real_dependents():
    from eai.column_impact import documented_dependents

    items = [{"kind": "view", "name": "db.bi.v_month"}, {"kind": "measure", "name": "[Target Rate]"},
             {"kind": "metric_dictionary", "name": "Tickets[Target Rate]"},
             {"kind": "metric_dictionary", "name": "Tickets[Support Tickets]"},
             {"kind": "asset_dictionary", "name": "bi.v_month"}, {"kind": "asset_dictionary", "name": "bi.v_tickets"},
             {"kind": "asset_dictionary", "name": "bi.v_other"}]
    kept = {i["name"] for i in documented_dependents(items, "db.bi.v_tickets.met_target")}
    assert kept == {"db.bi.v_month", "[Target Rate]", "Tickets[Target Rate]", "bi.v_month", "bi.v_tickets"}
