"""Phase 2 tools as MCP servers (FastMCP).

Four servers, each usable from an IDE over stdio (``eai mcp <server>``) and by the agents in process:

  knowledge-search   read   hybrid search over every indexed passage; passages by ID
  knowledge-graph    read   find nodes, a node's edges, impact and dependencies
  data-sandbox       read   tables and views of the read-only PetClinic copy; checked SELECT queries
  change-desk        write  file change tickets in a mock tracker, only with a person's approval of the payload

Inputs and outputs are Pydantic models, so every tool publishes its JSON schemas. A refused or failed
call is a tool error whose text is JSON: ``{"code": ..., "message": ..., "hint": ...}``. Unexpected
exceptions are masked, so internals (paths, stack traces) never reach a model.
"""

from eai.mcp.servers import SERVERS, build_server, build_servers

__all__ = ["SERVERS", "build_server", "build_servers"]
