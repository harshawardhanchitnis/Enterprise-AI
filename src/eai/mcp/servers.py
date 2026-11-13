"""Builds the four MCP servers from the settings (and, for knowledge-search, a loaded runtime)."""

from __future__ import annotations

from fastmcp import FastMCP

from eai.config import Settings
from eai.graph import GraphStore

SERVERS = ("knowledge-search", "knowledge-graph", "data-sandbox", "change-desk")
READ_SERVERS = SERVERS[:3]


def build_server(name: str, settings: Settings, runtime=None) -> FastMCP:
    """One server by name. knowledge-search needs the index, so it loads a runtime unless given one."""
    if name == "knowledge-search":
        from eai.mcp import knowledge_search
        from eai.runtime import build_runtime

        return knowledge_search.build(runtime or build_runtime(settings, llm=None))
    if name == "knowledge-graph":
        from eai.mcp import knowledge_graph

        return knowledge_graph.build(runtime.graph if runtime else GraphStore(settings.graph_db_url),
                                     {s.name: s.system for s in settings.sources})
    if name == "data-sandbox":
        from eai.mcp import data_sandbox

        return data_sandbox.build(settings.sandboxes())
    if name == "change-desk":
        from eai.control.approvals import ApprovalSigner
        from eai.mcp import change_desk

        graph = runtime.graph if runtime else GraphStore(settings.graph_db_url)
        known_passage = (lambda pid: pid in runtime.store.by_id) if runtime else None
        return change_desk.build(change_desk.ChangeDesk(settings.agents.change_desk),
                                 ApprovalSigner.from_key_file(settings.agents.approval_key),
                                 known_passage=known_passage, known_node=lambda nid: graph.node(nid) is not None)
    raise KeyError(f"Unknown MCP server '{name}'. Known: {list(SERVERS)}")


def build_servers(settings: Settings, runtime) -> dict[str, FastMCP]:
    return {name: build_server(name, settings, runtime) for name in SERVERS}
