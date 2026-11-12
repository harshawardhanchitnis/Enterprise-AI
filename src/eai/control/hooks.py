"""Hooks around every tool call an agent makes.

Pre-tool hooks run before the call reaches a server; the first that denies it stops it:
  * permission: the role may use the tool (its allow-list), and a write carries an approval token;
  * budget: a run may make at most so many tool calls, and so many database queries;
  * data access: row-level data (query results, sample rows) only for a run started by a user with the
    data role (runs started locally, with logins off, are not limited).
Post-tool hooks run after every call, allowed or denied:
  * audit: one row per call in the control store's audit log (approval tokens reduced to a description).

The hooks are code, not prompt text: a model steered by an injection still cannot get past them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class ToolCall:
    thread_id: str | None
    role: str
    tool: str
    args: dict
    meta: dict = field(default_factory=dict)


@dataclass
class Denial:
    hook: str
    code: str
    message: str
    hint: str | None = None


PreHook = Callable[[ToolCall], Denial | None]
PostHook = Callable[[ToolCall, object], None]


def permission_hook(role_tools: dict[str, tuple[str, ...]], write_tools: frozenset[str]) -> PreHook:
    def check(call: ToolCall) -> Denial | None:
        allowed = role_tools.get(call.role, ())
        if call.tool not in allowed:
            return Denial("permission", "not_permitted", f"The {call.role} may not use '{call.tool}'.",
                          f"Use one of {list(allowed)}.")
        if call.tool in write_tools and not call.args.get("approval"):
            return Denial("permission", "approval_required", f"'{call.tool}' changes the tracker and needs a "
                          "person's approval first.", "The workflow asks for approval; agents cannot approve.")
        return None
    return check


def budget_hook(store, max_calls: int, max_queries: int) -> PreHook:
    """Counts come from the audit log, so they survive a crash and a resume."""
    def check(call: ToolCall) -> Denial | None:
        if not call.thread_id:
            return None
        if store.tool_calls(call.thread_id) >= max_calls:
            return Denial("budget", "budget_exhausted", f"This run has used its {max_calls} tool calls.",
                          "Report what you have found so far.")
        if call.tool == "run_select" and store.tool_calls(call.thread_id, "run_select") >= max_queries:
            return Denial("budget", "budget_exhausted", f"This run has used its {max_queries} database queries.",
                          "Report from the query results you already have.")
        return None
    return check


ROW_TOOLS = frozenset({"run_select", "describe_table"})  # return rows; list_tables gives names and counts only


def data_role_hook(store) -> PreHook:
    def check(call: ToolCall) -> Denial | None:
        if call.tool not in ROW_TOOLS or not call.thread_id:
            return None
        started = store.run_user(call.thread_id)
        if started is None or "data" in started[1]:
            return None
        return Denial("data_access", "needs_data_role",
                      f"Rows from the sample database need the data role; {started[0]} has {', '.join(started[1])}.",
                      "Answer from table and column names (list_tables, the graph) instead of rows.")
    return check


def audit_hook(store) -> PostHook:
    def log(call: ToolCall, outcome) -> None:
        code = None if outcome.ok else (outcome.error or {}).get("code")
        store.audit(call.thread_id, call.role, call.tool, call.args, outcome.ok, code, outcome.ms,
                    call.meta.get("denied_by"))
    return log
