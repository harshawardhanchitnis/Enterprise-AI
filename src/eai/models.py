"""Shared data models: passages (what search returns) and graph nodes and edges.

Edge direction convention: every dependency edge points from the dependent to the thing it
depends on (a view *reads* a table, a method *calls* a method, a field *maps_to* a column).
The impact of changing X is therefore everything that reaches X by following edges backwards,
plus data lineage: whatever a reached job or routine *writes* is downstream of X too.
``contains`` edges are structural (a class contains a method) and ``precedes`` edges are control-flow
order between ETL tasks; neither carries impact on its own.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Layer = Literal["code", "api", "data", "etl", "bi", "doc", "ai"]
Confidence = Literal["verified", "possible"]

STRUCTURAL_EDGES = frozenset({"contains", "precedes"})
FLOW_EDGES = frozenset({"writes"})  # data lineage: what a writer writes is downstream of what it reads


class Passage(BaseModel):
    """One citable piece of evidence with a stable ID and its exact source location."""

    id: str
    source: str
    path: str
    layer: Layer
    language: str
    kind: str
    symbol: str
    start_line: int
    end_line: int
    commit: str | None = None
    commit_date: str | None = None
    text: str
    node_id: str | None = None

    def location(self) -> str:
        return f"{self.path}#L{self.start_line}-L{self.end_line}"


class Node(BaseModel):
    id: str
    kind: str
    layer: Layer
    name: str
    source: str
    path: str | None = None
    passage_id: str | None = None
    props: dict = Field(default_factory=dict)


class Edge(BaseModel):
    src: str
    dst: str
    type: str
    evidence: str | None = None
    confidence: Confidence = "verified"
    props: dict = Field(default_factory=dict)


class ConnectorResult(BaseModel):
    passages: list[Passage] = Field(default_factory=list)
    nodes: list[Node] = Field(default_factory=list)
    edges: list[Edge] = Field(default_factory=list)
    facts: list[dict] = Field(default_factory=list)

    def extend(self, other: ConnectorResult) -> None:
        self.passages.extend(other.passages)
        self.nodes.extend(other.nodes)
        self.edges.extend(other.edges)
        self.facts.extend(other.facts)
