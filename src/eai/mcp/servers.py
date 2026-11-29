"""Builds the four MCP servers from the settings (and, for knowledge-search, a loaded runtime)."""

from __future__ import annotations

import os

from fastmcp import FastMCP
from fastmcp.client.transports import StreamableHttpTransport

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
        from eai.control import ApprovalSigner, ControlStore
        from eai.mcp import change_desk
        from eai.retrieval.stores import PassageStore

        graph = runtime.graph if runtime else GraphStore(settings.graph_db_url)
        passages = runtime.store if runtime else PassageStore.load(settings.index_dir)
        signer = ApprovalSigner.from_key_file(settings.agents.approval_key)
        control = ControlStore(settings.agents.control_db, signer)
        desk = change_desk.ChangeDesk(settings.agents.change_desk)

        def current_approval(request_id: str, approval: str, idem_key: str | None) -> bool:
            request = control.get(request_id)
            if request is None or request.status != "approved" or request.tool != "file_ticket":
                return False
            return idem_key == f"{request.thread_id}:{request_id}" and control.token(request_id) == approval

        def apply_change(plan: dict, ticket_id: str) -> dict:
            from eai.changes import apply_plan

            return apply_plan(settings, plan, ticket_id)  # a sandbox copy under data/changes/; sources untouched

        return change_desk.build(desk, signer, known_passage=passages.by_id.__contains__,
                                 known_node=lambda nid: graph.node(nid) is not None,
                                 current_approval=current_approval, apply_change=apply_change)
    raise KeyError(f"Unknown MCP server '{name}'. Known: {list(SERVERS)}")


def service_token(settings: Settings) -> str:
    return (settings.data_dir / "mcp-service.key").read_text(encoding="utf-8").strip()


def build_servers(settings: Settings, runtime, *, remote: bool = True) -> dict[str, FastMCP | StreamableHttpTransport]:
    if remote and os.getenv("EAI_MCP_HTTP") == "1":
        token = service_token(settings)
        return {name: StreamableHttpTransport(f"http://{name}:8100/mcp", auth=token) for name in SERVERS}
    return {name: build_server(name, settings, runtime) for name in SERVERS}
