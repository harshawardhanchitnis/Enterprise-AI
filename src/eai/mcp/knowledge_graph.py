"""MCP server knowledge-graph (read only): nodes, edges, impact and dependencies across code, data, ETL and BI."""

from typing import Annotated, Literal

from fastmcp import FastMCP
from pydantic import BaseModel, Field

from eai.graph import GraphStore
from eai.mcp.common import READ_ONLY, StrList, fail

EDGE_LIMIT = 60
WALK_LIMIT = 80


class NodeRef(BaseModel):
    id: str
    kind: str | None
    layer: str | None
    name: str | None
    path: str | None = None
    passage_id: str | None = Field(default=None, description="Passage to cite for this node")


class EdgeRef(BaseModel):
    src: str
    dst: str
    type: str = Field(description="reads, writes, calls, maps_to, references, ...; src depends on dst")
    confidence: str = Field(description="verified (parsed) or possible (inferred)")
    evidence: str | None = Field(default=None, description="Passage ID the edge was read from")


class NodeDetail(NodeRef):
    source: str | None = None
    depends_on: list[EdgeRef] = Field(description="Outgoing edges: what this node uses")
    used_by: list[EdgeRef] = Field(description="Incoming edges: what uses this node")
    truncated: bool


class Reached(NodeRef):
    depth: int
    confidence: str
    effect: str | None = Field(default=None, description="schema (the object itself changes) or data (its rows)")
    via: list[EdgeRef]


class Walk(BaseModel):
    node: str
    direction: Literal["impact", "dependencies"]
    total: int
    items: list[Reached]
    truncated: bool


class Trace(BaseModel):
    center: NodeRef
    nodes: list[NodeRef]
    edges: list[EdgeRef]
    truncated: bool


def _ref(nid: str, data: dict) -> NodeRef:
    return NodeRef(id=nid, kind=data.get("kind"), layer=data.get("layer"), name=data.get("name"),
                   path=data.get("path"), passage_id=data.get("passage_id"))


def build(graph: GraphStore, system_of_source: dict[str, str] | None = None) -> FastMCP:
    mcp = FastMCP("knowledge-graph", mask_error_details=True, instructions=(
        "The dependency graph of the demo estate. Edges point from the dependent to what it depends on. "
        "Find a node ID with find_nodes, then ask for its impact (what may break if it changes) or its "
        "dependencies (what it needs)."))

    sources = dict(system_of_source or {})
    known_systems = sorted(set(sources.values()))

    def need(nid: str) -> None:
        if graph.node(nid) is None:
            hits = graph.search_nodes(nid.split(":")[-1], 5)
            fail("not_found", f"No graph node with ID '{nid}'.",
                 "Did you mean: " + ", ".join(h["id"] for h in hits) if hits else "Find IDs with find_nodes.")

    @mcp.tool(annotations=READ_ONLY)
    def find_nodes(
        query: Annotated[str, Field(min_length=1, max_length=200, description="A name or part of one, e.g. owners.telephone")],
        kinds: Annotated[StrList | None, Field(max_length=10, description="Only these kinds: table, view, column, method, measure, visual, procedure, ...")] = None,
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
        systems: Annotated[StrList | None, Field(max_length=5, description=f"Only nodes of these systems: {known_systems}")] = None,
    ) -> list[NodeRef]:
        """Graph nodes whose name matches, best matches first."""
        if not systems:
            return [NodeRef(**h) for h in graph.search_nodes(query, limit, kinds)]
        unknown = [s for s in systems if s not in known_systems]
        if unknown:
            fail("unknown_system", f"Unknown system(s) {unknown}.", f"Use one of {known_systems}, or leave systems empty.")
        hits = [h for h in graph.search_nodes(query, limit * 10, kinds)
                if sources.get(graph.graph.nodes[h["id"]].get("source")) in systems]
        return [NodeRef(**h) for h in hits[:limit]]

    @mcp.tool(annotations=READ_ONLY)
    def get_node(id: Annotated[str, Field(min_length=1, max_length=600, description="A node ID from find_nodes")]) -> NodeDetail:
        """One node with its direct edges in both directions."""
        need(id)
        n = graph.node(id)
        outs, ins = n["out"], n["in"]
        return NodeDetail(**_ref(id, n).model_dump(), source=n.get("source"),
                          depends_on=[EdgeRef(**e) for e in outs[:EDGE_LIMIT]],
                          used_by=[EdgeRef(**e) for e in ins[:EDGE_LIMIT]],
                          truncated=len(outs) > EDGE_LIMIT or len(ins) > EDGE_LIMIT)

    def walk(nid: str, depth: int, direction: Literal["impact", "dependencies"], lineage: bool = True) -> Walk:
        need(nid)
        items = graph.impact(nid, depth, data_lineage=lineage) if direction == "impact" else graph.dependencies(nid, depth)
        return Walk(node=nid, direction=direction, total=len(items), truncated=len(items) > WALK_LIMIT,
                    items=[Reached(**{**i, "via": [EdgeRef(**e) for e in i["via"]]}) for i in items[:WALK_LIMIT]])

    @mcp.tool(annotations=READ_ONLY)
    def impact(id: Annotated[str, Field(min_length=1, max_length=600)],
               depth: Annotated[int, Field(ge=1, le=12)] = 8,
               include_data_lineage: Annotated[bool, Field(description=(
                   "Also list what sees changed rows (effect 'data'). Set false for a rename or a dropped "
                   "column, which change no rows."))] = True) -> Walk:
        """What may break if this node changes (effect 'schema'), directly or downstream, with the path that links
        each one; with include_data_lineage, also whoever sees its rows change (effect 'data')."""
        return walk(id, depth, "impact", include_data_lineage)

    @mcp.tool(annotations=READ_ONLY)
    def dependencies(id: Annotated[str, Field(min_length=1, max_length=600)],
                     depth: Annotated[int, Field(ge=1, le=12)] = 8) -> Walk:
        """What this node depends on, directly or upstream."""
        return walk(id, depth, "dependencies")

    @mcp.tool(annotations=READ_ONLY)
    def trace_lineage(id: Annotated[str, Field(min_length=1, max_length=600)],
                      direction: Literal["upstream", "downstream"] = "upstream",
                      limit: Annotated[int, Field(ge=5, le=80)] = 25) -> Trace:
        """Trace inputs, producers, schedules and shared report models, or downstream reports. This
        operational lineage may include affected rows. Use impact for the narrower schema-break question."""
        from eai.workspaces import operational_trace

        need(id)
        traced = operational_trace(graph, id, direction, limit=limit)
        return Trace(center=NodeRef(**traced["center"]), nodes=[NodeRef(**n) for n in traced["nodes"]],
                     edges=[EdgeRef(**e) for e in traced["edges"]], truncated=traced["truncated"])

    return mcp
