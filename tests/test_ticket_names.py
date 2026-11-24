"""A change ticket may name only tables and columns the indexed estate has (outside review, 23 November 2026)."""

import networkx as nx

from eai.agents.action import _known_columns, unknown_names


class Graph:
    def __init__(self, nodes):
        self.graph = nx.MultiDiGraph()
        for nid, kind, name in nodes:
            self.graph.add_node(nid, kind=kind, name=name)


GRAPH = Graph([
    ("data:table:owners", "table", "owners"),
    ("data:column:owners.last_name", "column", "owners.last_name"),
    ("data:column:owners.telephone", "column", "owners.telephone"),
    ("data:view:analytics.v_owner_contacts", "view", "analytics.v_owner_contacts"),
    ("data:column:analytics.v_owner_contacts.owner_name", "column", "analytics.v_owner_contacts.owner_name"),
    ("data:column:analytics.v_owner_contacts.telephone", "column", "analytics.v_owner_contacts.telephone"),
])


def test_a_column_the_view_does_not_have_is_found_written_out_or_dotted():
    assert unknown_names(GRAPH, "Rename the last_name column in analytics.v_owner_contacts.") == [
        "analytics.v_owner_contacts.last_name"]
    assert unknown_names(GRAPH, "Drop analytics.v_owner_contacts.fax_number.") == ["analytics.v_owner_contacts.fax_number"]


def test_real_names_new_names_and_other_dotted_names_pass():
    text = ("Rename owners.telephone to owners.phone_number; update analytics.v_owner_contacts.telephone and "
            "owners.last_name; add column owners.email; see org.example.Owner and docs/views.sql.")
    assert unknown_names(GRAPH, text) == []


def test_the_retry_hint_lists_the_tables_real_columns():
    assert _known_columns(GRAPH, "analytics.v_owner_contacts") == ["owner_name", "telephone"]
