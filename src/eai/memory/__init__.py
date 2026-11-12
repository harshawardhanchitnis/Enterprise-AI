"""Phase 3 memory: conversations with a running summary, the user's profile, the team's approved glossary
and lessons, and "forget me"; see service.py and docs/memory-policy.md."""

from eai.memory.service import LOCAL_USER, MemoryContext, MemoryService, open_store

__all__ = ["LOCAL_USER", "MemoryContext", "MemoryService", "open_store"]
