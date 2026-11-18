"""Static model checks and snapshot export comparison."""

import base64
import zlib
from types import SimpleNamespace

import networkx as nx
import pytest
from fastapi.testclient import TestClient

from eai.api.main import create_app
from eai.connectors.snapshots import compare_export, read_embedded
from eai.powerbi_review import relationship_check
from eai.runtime import build_runtime


def embedded(csv: bytes) -> str:
    encoder = zlib.compressobj(wbits=-15)
    payload = base64.b64encode(encoder.compress(csv) + encoder.flush()).decode()
    return f'''table Test
    partition Test = m
        source =
            let
                Encoded = Text.Combine({{"{payload}"}}),
                Bytes = Binary.Decompress(Binary.FromText(Encoded, BinaryEncoding.Base64), Compression.Deflate),
                Parsed = Csv.Document(Bytes),
                Headers = Table.PromoteHeaders(Parsed)
            in
                Headers
'''


def test_bound_export_multiset_and_invalid_partition(tmp_path):
    model = tmp_path / "Test.tmdl"
    model.write_text(embedded(b"id,amount\n1,3\n2,4\n"), encoding="utf-8")
    export = tmp_path / "test.csv"
    export.write_text("id,amount\n2,4\n1,3\n", encoding="utf-8")
    graph = nx.MultiDiGraph()
    graph.add_node("model", source="sample", path="Test.tmdl", kind="table")
    graph.add_node("sql", source="sample", name="bi.v_test", kind="view")
    graph.add_edge("model", "sql", type="snapshot_of", props={"export_csv": "test.csv"})
    rt = SimpleNamespace(settings=SimpleNamespace(source=lambda _: SimpleNamespace(path=tmp_path)),
                         graph=SimpleNamespace(graph=graph))
    assert compare_export(rt, "model")["status"] == "match"
    export.write_text("id,amount\n2,4\n1,5\n", encoding="utf-8")
    assert compare_export(rt, "model")["unmatched_rows"] == 2
    with pytest.raises(ValueError, match="unsupported transformations"):
        read_embedded(model.read_text(encoding="utf-8") + "\nTable.SelectRows(Headers, each true)")


def test_model_review_tracks_relationships_and_usage(indexed):
    settings, _ = indexed
    rt = build_runtime(settings)
    with TestClient(create_app(rt)) as client:
        resp = client.get("/api/powerbi/model-review", params={"model": "Shop"})
        assert resp.status_code == 200
        report = resp.json()
        assert report["relationships"][0]["cardinality"] == "many-to-one"
        assert "Customer Phones → Order Totals" == report["relationships"][0]["filter"]
        assert any(f["rule"] == "missing_format" and "Revenue" in f["object"] for f in report["findings"])
        assert all(f["file"] and f["evidence"] for f in report["findings"])
        assert not any(f["rule"] == "unused_measure" and "Missing Phones" in f["object"] for f in report["findings"])
        res = client.post("/api/chat", json={"query": "Review the Shop Power BI model."})
        assert "powerbi_model_review" in res.text and "Relationships (1)" in res.text


def test_inactive_bidirectional_and_multiple_relationship_paths():
    graph = nx.MultiDiGraph()
    for label in ("Fact", "City", "Product", "Territory"):
        graph.add_node(label, name=f"{label}[Key]", props={"table": label})
    for a, b, active, direction in [
        ("Fact", "City", True, "oneDirection"), ("Fact", "Product", True, "oneDirection"),
        ("City", "Territory", True, "oneDirection"), ("Product", "Territory", True, "oneDirection"),
        ("City", "Product", False, "bothDirections"),
    ]:
        graph.add_edge(a, b, type="relates_to", evidence="relationships", props={
            "active": active, "cross_filter": direction, "from_cardinality": "many", "to_cardinality": "one",
        })
    p = SimpleNamespace(source="model", path="relationships.tmdl", start_line=1)
    rt = SimpleNamespace(graph=SimpleNamespace(graph=graph), store=SimpleNamespace(by_id={"relationships": p}))
    flagged = []
    checked = relationship_check(rt, dict(graph.nodes(data=True)), flagged)
    assert len(checked) == 5
    assert {f["rule"] for f in flagged} == {
        "inactive_relationship", "bidirectional_relationship", "ambiguous_filter_paths",
    }


def test_only_explicit_review_requests_take_the_question():
    from eai.powerbi_review import is_review_request

    for asked in ("Run the Power BI model review for Cedarline", "Can you check the Power BI model for Cedarline?",
                  "Review relationships in ClinicOperations", "Any problems with the ClinicOperations model?",
                  "Are there unused measures in CommerceSales?"):
        assert is_review_request(asked), asked
    for asked in ("Check which SQL views the Cedarline Power BI model imports.", "What does the Cedarline model contain?",
                  "Explain the relationships in the Cedarline model", "Can you check an embedded model snapshot too?"):
        assert not is_review_request(asked), asked
