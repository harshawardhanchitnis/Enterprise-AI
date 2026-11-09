import json
import zipfile
from pathlib import Path

import pytest

from eai.connectors import FileContext
from eai.connectors.powerbi_model import (
    PbixConnector,
    TmdlConnector,
    dax_references,
    m_sources,
    model_name_from_path,
    parse_tmdl,
    pbix_model,
)
from eai.connectors.powerbi_report import ReportConnector, field_refs, layout_result
from eai.graph import GraphStore

PBI = Path(__file__).parent / "fixtures" / "mini" / "powerbi"
TABLE = "Shop.SemanticModel/definition/tables/Customer Phones.tmdl"


def _ctx(rel: str, **kw) -> FileContext:
    return FileContext(source="bi", path=rel, text=(PBI / rel).read_text(encoding="utf-8"), commit="abc1234",
                       root=PBI, abs_path=PBI / rel, **kw)


def test_tmdl_parser_reads_quoted_names_multiline_measures_and_partitions():
    text = (PBI / TABLE).read_text(encoding="utf-8")
    table = parse_tmdl(text)[0]
    assert table.kind == "table" and table.name == "Customer Phones"
    kinds = [(c.kind, c.name) for c in table.children]
    assert kinds == [("measure", "Customers"), ("measure", "Missing Phones"), ("column", "full_name"),
                     ("column", "phone"), ("partition", "Customer Phones")]
    customers, missing = table.children[0], table.children[1]
    assert customers.description == "How many customers are in view."
    assert customers.props["formatString"] == "#,0"
    assert "CALCULATE([Customers]" in missing.expression and missing.props["formatString"] == "#,0"
    lines = text.splitlines()
    assert lines[missing.start - 1].strip().startswith("measure 'Missing Phones'")
    assert lines[missing.end - 1].strip() == "formatString: #,0"
    assert 'Item="v_customer_phones"' in table.children[-1].props["source"]


def test_dax_references_skip_strings_and_comments():
    expr = "// [Ignored]\nCALCULATE([Customers], ISBLANK('Customer Phones'[phone]) || Sales[x] = \"[NotARef]\")"
    assert dax_references(expr) == [(None, "Customers"), ("Customer Phones", "phone"), ("Sales", "x")]


def test_m_sources_navigation_and_native_queries():
    nav = 'let Source = PostgreSQL.Database("h", "db"), v = Source{[Schema="reporting",Item="v_customer_phones"]}[Data] in v'
    assert m_sources(nav) == ["reporting.v_customer_phones"]
    native = 'Value.NativeQuery(Source, "SELECT a FROM reporting.v_order_totals o JOIN sales.orders s ON 1=1")'
    assert m_sources(native) == ["reporting.v_order_totals", "sales.orders"]
    # SQL Server: the database in Sql.Database qualifies names; the schema defaults to dbo
    tsql = 'Sql.Database("srv", "DW", [Query="SELECT * FROM dbo.FactSales f#(lf)JOIN Dim f2 ON 1=1"])'
    assert m_sources(tsql) == ["dw.dbo.factsales", "dw.dbo.dim"]
    nav_tsql = 'let S = Sql.Database("srv", "DW"), t = S{[Schema="Fact",Item="Sale"]}[Data] in t'
    assert m_sources(nav_tsql) == ["dw.fact.sale"]


def test_tmdl_connector_builds_lineage_edges():
    r = TmdlConnector().parse(_ctx(TABLE))
    edges = {(e.type, e.src, e.dst) for e in r.edges}
    assert ("reads", "bi:table:Shop/Customer Phones", "data:table:reporting.v_customer_phones") in edges
    assert ("maps_to", "bi:column:Shop/Customer Phones.phone", "data:column:reporting.v_customer_phones.phone") in edges
    assert ("uses", "bi:measure:Shop/Customer Phones.Missing Phones", "bi:ref:Shop/|Customers") in edges
    measure = next(p for p in r.passages if p.kind == "measure" and p.symbol.endswith("[Missing Phones]"))
    assert measure.id.startswith("bi@abc1234:Shop.SemanticModel/definition/tables/Customer Phones.tmdl#L")
    assert "References: [Customers], Customer Phones[phone]" in measure.text


def test_calculated_column_and_relationship():
    r = TmdlConnector().parse(_ctx("Shop.SemanticModel/definition/tables/Order Totals.tmdl"))
    edges = {(e.type, e.src, e.dst) for e in r.edges}
    assert ("uses", "bi:column:Shop/Order Totals.Big Spender", "bi:ref:Shop/Order Totals|lifetime_total") in edges
    assert ("reads", "bi:table:Shop/Order Totals", "data:table:reporting.v_order_totals") in edges
    rel = TmdlConnector().parse(_ctx("Shop.SemanticModel/definition/relationships.tmdl"))
    assert [(e.type, e.src, e.dst) for e in rel.edges] == [
        ("relates_to", "bi:column:Shop/Order Totals.full_name", "bi:column:Shop/Customer Phones.full_name")]
    assert model_name_from_path("X/Sales.SemanticModel/definition/tables/T.tmdl") == "Sales"


def test_pbir_report_pages_visuals_and_field_refs():
    r = ReportConnector().parse(_ctx("Shop.Report/definition.pbir"))
    page = next(p for p in r.passages if p.kind == "report_page")
    assert page.symbol == "Shop > Contacts"
    assert "card 'Customers without a phone': [Missing Phones]" in page.text
    uses = {(e.src, e.dst) for e in r.edges if e.type == "uses"}
    assert ("bi:visual:Shop/Contacts/v1", "bi:ref:Shop/Customer Phones|Missing Phones") in uses
    assert ("bi:visual:Shop/Contacts/v2", "bi:ref:Shop/Customer Phones|phone") in uses  # inside an Aggregation


def test_legacy_layout_with_aliases_inside_json_strings():
    config = {"name": "vc1", "singleVisual": {"visualType": "barChart", "prototypeQuery": {
        "From": [{"Name": "o", "Entity": "Orders", "Type": 0}],
        "Select": [{"Measure": {"Expression": {"SourceRef": {"Source": "o"}}, "Property": "Revenue"}}]}}}
    layout = json.dumps({"sections": [{"displayName": "Sales", "visualContainers": [{"config": json.dumps(config)}]}]})
    ctx = FileContext(source="bi", path="Sales.pbix", text="", commit="abc1234")
    r = layout_result(layout, report="Sales", model="Sales", ctx=ctx, page_path="Sales.pbix")
    assert ("bi:visual:Sales/Sales/vc1", "bi:ref:Sales/Orders|Revenue") in {(e.src, e.dst) for e in r.edges}
    assert field_refs({"x": json.dumps({"Column": {"Expression": {"SourceRef": {"Entity": "T"}}, "Property": "c"}})}) \
        == [("Column", "T", "c")]


class _Frame:
    def __init__(self, rows):
        self.rows = rows

    def to_dict(self, orient):
        return self.rows


class _FakePbix:
    schema = _Frame([{"TableName": "Sales", "ColumnName": "amount", "PandasDataType": "float64"},
                     {"TableName": "LocalDateTable_1", "ColumnName": "Date", "PandasDataType": "datetime64"}])
    dax_columns = _Frame([])
    dax_measures = _Frame([{"TableName": "Sales", "Name": "Revenue", "Expression": "SUM(Sales[amount])",
                            "Description": None}])
    power_query = _Frame([{"TableName": "Sales", "Expression": 'Source{[Schema="dbo",Item="FactSales"]}[Data]'}])
    relationships = _Frame([])


def test_pbix_model_normalisation_and_layout(tmp_path):
    tables, rels = pbix_model(_FakePbix())
    assert [t.name for t in tables] == ["Sales"]  # internal date tables are dropped
    assert tables[0].measures[0].expression == "SUM(Sales[amount])"
    # a .pbix is a zip; the report layout is UTF-16 JSON at Report/Layout
    pbix = tmp_path / "Sales.pbix"
    layout = {"sections": [{"displayName": "Overview", "visualContainers": [{"config": json.dumps(
        {"name": "c1", "singleVisual": {"visualType": "card", "prototypeQuery": {"Select": [
            {"Measure": {"Expression": {"SourceRef": {"Entity": "Sales"}}, "Property": "Revenue"}}]}}})}]}]}
    with zipfile.ZipFile(pbix, "w") as z:
        z.writestr("Report/Layout", json.dumps(layout).encode("utf-16-le"))
    r = PbixConnector().parse(FileContext(source="bi", path="Sales.pbix", text="", commit="abc1234", abs_path=pbix))
    assert any(p.kind == "report_page" and p.symbol == "Sales > Overview" for p in r.passages)


def test_graph_traces_sql_column_through_view_into_power_bi(indexed):
    settings, _ = indexed
    impacted = {i["id"]: i for i in GraphStore(settings.graph_db_url).impact("data:column:customers.phone", 8)}
    assert "data:column:reporting.v_customer_phones.phone" in impacted
    assert "bi:column:Shop/Customer Phones.phone" in impacted
    measure = impacted["bi:measure:Shop/Customer Phones.Missing Phones"]
    assert [s["type"] for s in measure["via"]] == ["reads", "maps_to", "uses"]
    assert "bi:visual:Shop/Contacts/v1" in impacted       # card showing the measure
    assert "bi:visual:Shop/Contacts/v2" in impacted       # table showing the column
    # the bare [Customers] reference resolved to the measure in the same model
    deps = {d["id"] for d in GraphStore(settings.graph_db_url).dependencies("bi:measure:Shop/Customer Phones.Missing Phones")}
    assert "bi:measure:Shop/Customer Phones.Customers" in deps


def test_pbix_parts_that_would_decompress_too_far_are_refused(tmp_path):
    import zipfile

    from eai.connectors.powerbi_model import check_zip_sizes

    path = tmp_path / "big.pbix"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("Report/Layout", b"\0" * 2048)
    with zipfile.ZipFile(path) as z:
        check_zip_sizes(z, limit=4096)
        with pytest.raises(ValueError, match="decompress"):
            check_zip_sizes(z, limit=1024)
