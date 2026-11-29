"""Approved changes, applied to a sandbox copy of the sources and checked there (never to the sources themselves)."""

from eai.changes.rename import apply_plan, find_rename, plan_rename

__all__ = ["apply_plan", "find_rename", "plan_rename"]
