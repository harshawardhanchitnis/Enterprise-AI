"""MCP server knowledge-search (read only): hybrid search over every indexed passage, and passages by ID."""

from typing import Annotated, Literal

from fastmcp import FastMCP
from pydantic import BaseModel, Field

from eai.mcp.common import READ_ONLY, StrList, fail
from eai.runtime import Runtime

Mode = Literal["bm25", "vector", "hybrid", "hybrid_rerank"]


class Hit(BaseModel):
    id: str = Field(description="Passage ID: cite it, or open it with get_passage")
    source: str
    path: str
    layer: str
    kind: str
    symbol: str
    start_line: int
    end_line: int
    score: float
    node_id: str | None = Field(default=None, description="Graph node for this passage, if any")
    excerpt: str


class SearchResult(BaseModel):
    query: str
    mode: str
    systems: list[str] | None = Field(description="Systems searched; null means all of them")
    hits: list[Hit]


class PassageText(BaseModel):
    id: str
    source: str
    path: str
    layer: str
    kind: str
    symbol: str
    start_line: int
    end_line: int
    commit: str | None
    node_id: str | None = Field(description="Graph node for this passage, if any (use with knowledge-graph)")
    text: str
    truncated: bool


def build(rt: Runtime, include_graph_ids: bool = True) -> FastMCP:
    mcp = FastMCP("knowledge-search", mask_error_details=True, instructions=(
        "Search the indexed code, SQL, ETL, Power BI, API specs and documents of the demo estate. "
        "Every hit has a passage ID; cite it, and open the full passage with get_passage."))
    systems_known = list(rt.settings.systems())

    @mcp.tool(annotations=READ_ONLY)
    def search(
        query: Annotated[str, Field(min_length=1, max_length=500, description="What to look for, in plain words")],
        top_k: Annotated[int, Field(ge=1, le=20, description="How many passages to return")] = 8,
        systems: Annotated[StrList | None, Field(max_length=5, description=f"Limit to these systems: {systems_known}")] = None,
        mode: Annotated[Mode | None, Field(description="Retrieval mode; default from the config")] = None,
    ) -> SearchResult:
        """Find the passages most relevant to a question (BM25 plus vectors, fused and reranked)."""
        try:
            if rt.enhanced_search and not systems:
                from eai.answer.architecture import named_systems

                systems = named_systems(rt, query) or None
            sources, how = rt.scope(query, systems, auto=False)
        except KeyError as exc:
            fail("unknown_system", str(exc.args[0]), f"Use one of {systems_known}, or leave systems empty.")
        res = (rt.retriever.search_evidence(query, top_k, mode, None, sources, graph=rt.graph)
               if rt.enhanced_search else rt.retriever.search(query, top_k, mode, None, sources))
        return SearchResult(query=res.query, mode=res.mode, systems=how["systems"], hits=[
            Hit(id=h.passage.id, source=h.passage.source, path=h.passage.path, layer=h.passage.layer,
                kind=h.passage.kind, symbol=h.passage.symbol, start_line=h.passage.start_line,
                end_line=h.passage.end_line, score=round(h.score, 6),
                node_id=h.passage.node_id if include_graph_ids else None,
                excerpt=h.passage.text[:600])
            for h in res.hits])

    @mcp.tool(annotations=READ_ONLY)
    def get_passage(
        id: Annotated[str, Field(min_length=1, max_length=600, description="A passage ID from search")],
        max_chars: Annotated[int, Field(ge=200, le=12000)] = 4000,
        focus: Annotated[str, Field(max_length=500, description="Optional symbol/field to locate inside a long passage")] = "",
    ) -> PassageText:
        """The full text and exact location of one passage."""
        p = rt.store.by_id.get(id)
        if p is None:
            fail("not_found", f"No passage with ID '{id}'.", "Use an ID exactly as search returned it.")
        from eai.source_evidence import excerpt

        return PassageText(id=p.id, source=p.source, path=p.path, layer=p.layer, kind=p.kind, symbol=p.symbol,
                           start_line=p.start_line, end_line=p.end_line, commit=p.commit,
                           node_id=p.node_id if include_graph_ids else None,
                           text=excerpt(p.text, focus, max_chars) if focus else p.text[:max_chars], truncated=len(p.text) > max_chars)

    if include_graph_ids:
        @mcp.tool(annotations=READ_ONLY)
        def inspect_asset(
            id: Annotated[str, Field(min_length=1, max_length=600, description="A graph node ID returned by search/find_nodes")],
            focus: Annotated[str, Field(max_length=500, description="The question or field whose source path needs explanation")] = "",
        ) -> dict:
            """Inspect a full call/source path with actual source windows, field mappings, DAX and confidence.
            Prefer this after locating an endpoint, method or BI field; it follows upstream dependencies.
            """
            from eai.source_evidence import inspect

            if id not in rt.graph.graph:
                fail("not_found", "No graph node with that ID.", "Use an ID from search/find_nodes.")
            return inspect(rt.graph, rt.store.by_id.get, id, focus)

    return mcp
