import pytest

from eai.config import PROJECT_ROOT, load_settings
from eai.connectors.base import FileContext
from eai.connectors.wiki import WikiConnector
from eai.graph import GraphStore, build_graph
from eai.ingest.pipeline import collect, source_systems
from eai.models import Node


def test_wiki_mentions_require_an_exact_or_unique_scoped_name():
    raw = WikiConnector(("warehouse",)).parse(FileContext(
        source="wiki", path="catalog.md", commit="abcd1234", text="""# Warehouse catalogue
## Dimension tables
| City | City statistics |
Use the table `Warehouse.App.Orders` and the column [App].[Orders].[Order_ID].
The name `History` is ambiguous. `Outside` belongs to a different estate.
In an unrelated database use `Other.App.Orders`.
"""))

    def asset(name, source="warehouse", kind="table"):
        return Node(id=f"data:{kind}:{name}", name=name, source=source, layer="data", kind=kind)

    nodes = raw.nodes + [asset("warehouse.dimension.city"), asset("warehouse.app.orders"),
                         asset("warehouse.app.orders.order_id", kind="column"), asset("warehouse.app.history"),
                         asset("warehouse.other.history"), asset("different.data.outside", "other")]
    _, edges = build_graph(nodes, raw.edges, raw.facts, {"wiki": "wiki", "warehouse": "wwi", "other": "other"})
    mentions = {e.dst: e for e in edges if e.type == "mentions"}
    assert set(mentions) == {"data:table:warehouse.dimension.city", "data:table:warehouse.app.orders",
                             "data:column:warehouse.app.orders.order_id"}
    assert mentions["data:table:warehouse.dimension.city"].confidence == "possible"
    for dst in ("data:table:warehouse.app.orders", "data:column:warehouse.app.orders.order_id"):
        assert mentions[dst].confidence == "verified" and mentions[dst].props["line"] == 4
    by_pid = {p.id: p for p in raw.passages}
    assert all(by_pid[e.evidence].start_line <= e.props["line"] <= by_pid[e.evidence].end_line
               for e in mentions.values())


def test_pinned_wiki_links_exact_sql_to_oltp_and_catalog_shorthand_to_dw(tmp_path):
    doc = "docs/samples/wide-world-importers-dw-database-catalog.md"
    if not (PROJECT_ROOT / "data/repos/wwi-docs" / doc).exists() or not (
            PROJECT_ROOT / "data/repos/sql-server-samples").exists():
        pytest.skip("Fetch wwi-docs and sql-server-samples for the pinned integration test")
    settings = load_settings()
    raw, report = collect(settings)
    assert report.sources["wwi-wiki"]["files"] == 9
    store = GraphStore(f"sqlite:///{(tmp_path / 'wiki.db').as_posix()}")
    store.replace_all(*build_graph(raw.nodes, raw.edges, raw.facts, source_systems(settings)))
    section = f"doc:section:wwi-wiki/{doc}#wideworldimportersdw-database-catalog-tables-fact-tables"
    graph = store.graph
    assert graph[section]["data:table:wideworldimporters.sales.invoicelines"]["mentions"]["confidence"] == "verified"
    sale = graph[section]["data:table:wideworldimportersdw.fact.sale"]["mentions"]
    assert sale["confidence"] == "possible" and sale["props"]["line"] == 58
    allowed = {"wwi-oltp", "wwi-dw", "wwi-etl", "wwi-bi"}
    assert all(graph.nodes[v]["source"] in allowed for u, v, e in graph.edges(data=True)
               if e["type"] == "mentions" and graph.nodes[u]["source"] == "wwi-wiki")
