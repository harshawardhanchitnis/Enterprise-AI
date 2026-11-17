from collections import Counter

import pytest

from eai.config import PROJECT_ROOT, load_settings
from eai.connectors.base import FileContext
from eai.connectors.dbt import DbtConnector, column, resource
from eai.graph import GraphStore, build_graph
from eai.ingest.pipeline import collect, source_systems
from eai.models import ConnectorResult


def graph_for(tmp_path, files):
    raw = ConnectorResult()
    for path, text in files.items():
        raw.extend(DbtConnector().parse(FileContext(source="sample", path=path, text=text, commit="deadbeef")))
    store = GraphStore(f"sqlite:///{(tmp_path / 'dbt.db').as_posix()}")
    store.replace_all(*build_graph(raw.nodes, raw.edges, raw.facts))
    return raw, store


def test_traces_alias_and_star_through_models_to_declared_source_and_keeps_tests(tmp_path):
    raw, store = graph_for(tmp_path, {
        "models/definitions.yml": """version: 2
sources:
  - name: raw
    tables:
      - name: orders
        columns:
          - name: id
            description: Original order key
            tests: [not_null]
models:
  - name: mart
    columns:
      - name: order_id
        data_tests:
          - relationships:
              arguments:
                to: source('raw', 'orders')
                field: id
""",
        "models/staged.sql": "with upstream as (select * from {{ source('raw', 'orders') }}) "
                             "select id as order_id from upstream",
        "models/mart.sql": "select * from {{ ref('staged') }}",
        "tests/no_orders.sql": "select * from {{ ref('mart') }} where order_id is null",
    })
    mart = resource("sample", "model", "mart")
    staged = resource("sample", "model", "staged")
    orders = resource("sample", "source", "raw.orders")
    assert {i["id"] for i in store.dependencies(mart)} >= {staged, orders}
    reached = store.dependencies(column(mart, "order_id"))
    order_key = next(i for i in reached if i["id"] == column(orders, "id"))
    assert order_key["confidence"] == "verified" and order_key["depth"] == 2
    assert [step["dst"] for step in order_key["via"]] == [column(staged, "order_id"), column(orders, "id")]
    graph = store.graph
    relations = [(u, v) for u, v, d in graph.edges(data=True) if d["type"] == "tests"]
    assert (resource("sample", "test", "no_orders"), mart) in relations
    assert any(v == column(orders, "id") and "not_null" in u for u, v in relations)
    assert any(v == orders and "relationships" in u for u, v in relations)
    assert any(v == column(mart, "order_id") and "relationships" in u for u, v in relations)
    by_pid = {p.id: p for p in raw.passages}
    assert all(d["evidence"] in by_pid for _, _, d in graph.edges(data=True))
    assert "Original order key" in by_pid[graph.nodes[column(orders, "id")]["passage_id"]].text


def test_conditional_refs_are_possible_and_join_ambiguity_is_not_guessed(tmp_path):
    raw, store = graph_for(tmp_path, {
        "seeds/left.csv": "id,amount\n1,1234567",
        "seeds/right.csv": "id,amount\n1,9999999",
        "models/branch.sql": "{% if flag %}select id from {{ ref('left') }}{% endif %}",
        "models/ambiguous.sql": "select amount as total from {{ ref('left') }} l "
                                "join {{ ref('right') }} r on l.id=r.id",
        "models/explicit.sql": "select l.amount+r.amount as total from {{ ref('left') }} l "
                               "join {{ ref('right') }} r on l.id=r.id",
        "models/unknown.sql": "{# {{ ref('left') }} #}select * from {{ ref(var('dynamic')) }}",
    })
    node = lambda name: resource("sample", "model", name)  # noqa: E731
    graph = store.graph
    seed = resource("sample", "seed", "left")
    assert graph[node("branch")][seed]["reads"]["confidence"] == "possible"
    assert list(graph.out_edges(node("unknown"))) == []
    assert list(graph.out_edges(column(node("ambiguous"), "total"))) == []
    assert {i["id"] for i in store.dependencies(column(node("explicit"), "total"))} == {
        column(seed, "amount"), column(resource("sample", "seed", "right"), "amount"),
    }
    assert not any("1234567" in p.text or "9999999" in p.text for p in raw.passages)


def test_pinned_dbt_project_graph(tmp_path):
    if not (PROJECT_ROOT / "data/repos/dbt-codegen/integration_tests/dbt_project.yml").exists():
        pytest.skip("Fetch dbt-codegen with scripts/fetch_demo_estate.py for the pinned integration test")
    settings = load_settings()
    raw, report = collect(settings)
    assert report.sources["dbt-codegen"]["files"] == 42
    assert not any(where.startswith("dbt-codegen:") for where, _ in report.errors)
    store = GraphStore(f"sqlite:///{(tmp_path / 'actual.db').as_posix()}")
    store.replace_all(*build_graph(raw.nodes, raw.edges, raw.facts, source_systems(settings)))
    source = "dbt-codegen"
    child = resource(source, "model", "child_model")
    model = resource(source, "model", "model_data_a")
    seed = resource(source, "seed", "data__a_relation")
    assert {i["id"] for i in store.dependencies(child)} >= {model, seed}
    assert {i["id"] for i in store.dependencies(column(child, "col_a"))} == {
        column(model, "col_a"), column(seed, "col_a")}
    upstream = resource(source, "source", "codegen_integration_tests__data_source_schema.codegen_integration_tests__data_source_table")
    direct = resource(source, "model", "model_from_source")
    for field in ("my_integer_col", "my_bool_col"):
        result = store.dependencies(column(direct, field))
        assert [(i["id"], i["confidence"]) for i in result] == [(column(upstream, field), "verified")]
    test = resource(source, "test", "test_generate_unit_test_template_model_from_source")
    assert store.graph[test][direct]["tests"]["props"]["call_line"] == 6
    assert Counter(n["kind"] for _, n in store.graph.nodes(data=True) if n["source"] == source)["dbt_test"] == 28
