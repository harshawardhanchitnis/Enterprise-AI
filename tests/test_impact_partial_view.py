"""A view changed in one column: what reads the whole view is verified only when it uses that column (outside review,
23 November 2026: a metric reading owner_id and telephone was listed as a verified impact of owners.city)."""

from functools import partial

from eai.graph import GraphStore
from eai.models import Edge
from eai.models import Node as _Node

Node = partial(_Node, source="test")


def _store(tmp_path):
    def col(table, name, layer="data"):
        return Node(id=f"{layer}:column:{table}.{name}", kind="column", layer=layer, name=f"{table}.{name}")

    nodes = [Node(id="data:table:owners", kind="table", layer="data", name="owners"),
             col("owners", "city"), col("owners", "telephone"),
             Node(id="data:view:v_contacts", kind="view", layer="data", name="v_contacts"),
             col("v_contacts", "city"), col("v_contacts", "telephone"),
             Node(id="data:metric:no_phone", kind="metric", layer="data", name="Owners Without Phone"),
             Node(id="bi:table:Contacts", kind="table", layer="bi", name="Contacts"),
             Node(id="bi:column:Contacts.city", kind="column", layer="bi", name="Contacts.city")]
    edges = [Edge(src="data:table:owners", dst="data:column:owners.city", type="contains"),
             Edge(src="data:table:owners", dst="data:column:owners.telephone", type="contains"),
             Edge(src="data:view:v_contacts", dst="data:column:v_contacts.city", type="contains"),
             Edge(src="data:view:v_contacts", dst="data:column:v_contacts.telephone", type="contains"),
             Edge(src="data:view:v_contacts", dst="data:column:owners.city", type="reads"),
             Edge(src="data:view:v_contacts", dst="data:column:owners.telephone", type="reads"),
             # the metric's query names owner_id and telephone, not city
             Edge(src="data:metric:no_phone", dst="data:view:v_contacts", type="reads",
                  props={"idents": ["owner_id", "telephone"], "star": False}),
             # the Power BI table imports the whole view and holds a city column
             Edge(src="bi:table:Contacts", dst="data:view:v_contacts", type="reads"),
             Edge(src="bi:table:Contacts", dst="bi:column:Contacts.city", type="contains")]
    store = GraphStore(f"sqlite:///{(tmp_path / 'g.db').as_posix()}")
    store.replace_all(nodes, edges)
    return store


def test_a_metric_that_does_not_use_the_changed_column_is_only_possible(tmp_path):
    found = {r["name"]: r["confidence"] for r in _store(tmp_path).impact("data:column:owners.city")}
    assert found["v_contacts"] == "verified"
    assert found["Owners Without Phone"] == "possible"  # exposed if the view breaks, not shown to use city
    assert found["Contacts"] == "verified"  # holds a city column of its own


def test_a_metric_that_uses_the_changed_column_stays_verified(tmp_path):
    found = {r["name"]: r["confidence"] for r in _store(tmp_path).impact("data:column:owners.telephone")}
    assert found["Owners Without Phone"] == "verified"
    assert found["Contacts"] == "possible"  # imports the view but holds no telephone column
