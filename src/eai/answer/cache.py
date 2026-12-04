"""Saved answers for repeated questions, so asking the same thing again costs no model calls.

An answer is saved only when it is safe to give again word for word:
  - it passed the source review ("supported", or taken straight from the sources), and was not blocked,
    stopped or cut short by an error;
  - it was the first question of a conversation (a follow-up depends on the turns before it).

It is given again only when everything that shaped it is the same: the question (ignoring case and spacing),
the systems searched, the model, the answer length, the search settings, the person's memory background, the
index (its build time) and the prompt files. Rebuilding the index or editing a prompt therefore retires every
saved answer. Saved answers expire after `api.answer_cache_days` (0 turns the cache off).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

SAFE_STATUSES = ("supported", "source_backed")


def normalise(question: str) -> str:
    return " ".join(question.lower().split()).rstrip(" ?.!")


def fingerprint_files(*folders: Path) -> str:
    """A hash of the names and contents of every file under the folders (the prompts, the index manifest)."""
    digest = hashlib.sha256()
    for folder in folders:
        paths = [folder] if folder.is_file() else sorted(p for p in folder.rglob("*") if p.is_file())
        for p in paths:
            digest.update(p.as_posix().encode())
            digest.update(p.read_bytes())
    return digest.hexdigest()


class AnswerCache:
    def __init__(self, path: Path, days: float, version: str):
        self.path, self.days, self.version = path, days, version
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS answers (key TEXT PRIMARY KEY, created REAL NOT NULL, "
                         "retrieval TEXT NOT NULL, payload TEXT NOT NULL, hits INTEGER NOT NULL DEFAULT 0)")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    @property
    def enabled(self) -> bool:
        return self.days > 0

    def key(self, question: str, **settings) -> str:
        parts = {"q": normalise(question), "v": self.version, **settings}
        return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()

    def get(self, key: str) -> tuple[dict, dict, float] | None:
        """The saved retrieval event, final payload and save time, or None when absent or expired."""
        if not self.enabled:
            return None
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute("SELECT created, retrieval, payload FROM answers WHERE key = ?", (key,)).fetchone()
            if row is None:
                return None
            if time.time() - row[0] > self.days * 86400:
                conn.execute("DELETE FROM answers WHERE key = ?", (key,))
                return None
            conn.execute("UPDATE answers SET hits = hits + 1 WHERE key = ?", (key,))
        return json.loads(row[1]), json.loads(row[2]), row[0]

    def put(self, key: str, retrieval: dict, payload: dict) -> bool:
        """Save a finished answer if it is safe to give again. Returns whether it was saved."""
        if not self.enabled or payload.get("blocked") or payload.get("error") or not payload.get("final_text"):
            return False
        if (payload.get("llm_call") or {}).get("truncated"):  # an unfinished answer is not given again
            return False
        status = ((payload.get("citations") or {}).get("support") or {}).get("status")
        if status not in SAFE_STATUSES:
            return False
        keep = {k: v for k, v in payload.items() if k not in ("conversation_id", "memory", "llm_call", "cached")}
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("INSERT OR REPLACE INTO answers (key, created, retrieval, payload) VALUES (?, ?, ?, ?)",
                         (key, time.time(), json.dumps(retrieval, default=str), json.dumps(keep, default=str)))
        return True

    def clear(self) -> int:
        with self._lock, closing(self._connect()) as conn, conn:
            return conn.execute("DELETE FROM answers").rowcount
