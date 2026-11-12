"""Phase 2: a supervisor and specialist agents over the MCP tools, as a checkpointed LangGraph workflow.

  graph.py        the state machine, the checkpointer, and AgentService (run, stream, resume)
  supervisor.py   plan, replan, final answer; the verifier; the action agent
  specialists.py  Code Analyst, Data & BI Analyst, Impact Analyst (ReAct over their tools)
  checks.py       graph-vs-database contradictions that trigger a replan
  toolbox.py      which role may call which tool; evidence handles
  baseline.py     C1: one agent with every read tool, for comparison
"""

from eai.agents.graph import AgentService, ThreadError, build_graph, open_checkpointer

__all__ = ["AgentService", "ThreadError", "build_graph", "open_checkpointer"]
