"""Chat history: every conversation and its full messages, per user, for the conversation list in the web app.

Memory (eai/memory) keeps what the *model* should remember (the last turns and a running summary). History
keeps what the *person* saw: each question and the full answer with its sources, citations and diagram, so
an old conversation reopens exactly as it was. A user's history is theirs alone; "forget me" deletes it.

Feedback (thumbs up or down on an answer) is kept beside it, with a copy of the question and the answer so a
thumbs-down can become a candidate test case even after the conversation is deleted. "Forget me" deletes a
user's feedback too.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path

TITLE_CHARS = 80
MAX_LIST = 300

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    user TEXT NOT NULL,
    title TEXT NOT NULL,
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS conversations_user ON conversations(user, updated DESC);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    meta TEXT,
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_conversation ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS feedback (
    user TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    turn INTEGER NOT NULL,
    rating TEXT NOT NULL CHECK (rating IN ('up', 'down')),
    comment TEXT,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    meta TEXT,
    created REAL NOT NULL,
    PRIMARY KEY (user, conversation_id, turn)
);
CREATE INDEX IF NOT EXISTS feedback_rating ON feedback(rating, created DESC);
"""


def title_for(question: str) -> str:
    text = " ".join(question.split())
    return text if len(text) <= TITLE_CHARS else text[: TITLE_CHARS - 1].rstrip() + "…"


class HistoryStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with closing(self._connect()) as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex[:16]

    def taken(self, user: str, conv_id: str) -> bool:
        """True when the ID already names another user's conversation."""
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT user FROM conversations WHERE id = ?", (conv_id,)).fetchone()
        return row is not None and row["user"] != user

    def add(self, user: str, conv_id: str, role: str, content: str, meta: dict | None = None,
            title: str | None = None) -> None:
        """Append one message, creating the conversation on its first message. Another user's ID is refused."""
        now = time.time()
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute("SELECT user FROM conversations WHERE id = ?", (conv_id,)).fetchone()
            if row is None:
                conn.execute("INSERT INTO conversations (id, user, title, created, updated) VALUES (?, ?, ?, ?, ?)",
                             (conv_id, user, title_for(title or content), now, now))
            elif row["user"] != user:
                raise PermissionError("This conversation belongs to another user.")
            else:
                conn.execute("UPDATE conversations SET updated = ? WHERE id = ?", (now, conv_id))
            conn.execute("INSERT INTO messages (conversation_id, role, content, meta, created) VALUES (?, ?, ?, ?, ?)",
                         (conv_id, role, content, json.dumps(meta, ensure_ascii=False) if meta else None, now))

    def list(self, user: str, query: str | None = None) -> list[dict]:
        sql = ("SELECT c.id, c.title, c.created, c.updated, COUNT(m.id) AS messages FROM conversations c "
               "LEFT JOIN messages m ON m.conversation_id = c.id WHERE c.user = ?")
        args: list = [user]
        if query:
            sql += (" AND (c.title LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM messages s WHERE s.conversation_id = c.id "
                    "AND s.content LIKE ? ESCAPE '\\'))")
            like = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            args += [like, like]
        sql += " GROUP BY c.id ORDER BY c.updated DESC LIMIT ?"
        args.append(MAX_LIST)
        with closing(self._connect()) as conn:
            return [dict(r) for r in conn.execute(sql, args)]

    def get(self, user: str, conv_id: str) -> dict | None:
        with closing(self._connect()) as conn:
            conv = conn.execute("SELECT id, title, created, updated FROM conversations WHERE id = ? AND user = ?",
                                (conv_id, user)).fetchone()
            if conv is None:
                return None
            rows = conn.execute("SELECT role, content, meta, created FROM messages WHERE conversation_id = ? ORDER BY id",
                                (conv_id,)).fetchall()
            rated = {r["turn"]: r["rating"] for r in conn.execute(
                "SELECT turn, rating FROM feedback WHERE user = ? AND conversation_id = ?", (user, conv_id))}
        messages, turn = [], 0
        for r in rows:
            m = {"role": r["role"], "content": r["content"], "created": r["created"],
                 "meta": json.loads(r["meta"]) if r["meta"] else None}
            if r["role"] == "assistant":
                turn += 1
                m["feedback"] = rated.get(turn)
            messages.append(m)
        return {**dict(conv), "messages": messages}

    def rename(self, user: str, conv_id: str, title: str) -> bool:
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute("UPDATE conversations SET title = ? WHERE id = ? AND user = ?",
                               (title_for(title) or "Untitled", conv_id, user))
        return cur.rowcount > 0

    def delete(self, user: str, conv_id: str) -> bool:
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute("DELETE FROM conversations WHERE id = ? AND user = ?", (conv_id, user))
        return cur.rowcount > 0

    def forget(self, user: str) -> int:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM feedback WHERE user = ?", (user,))
            cur = conn.execute("DELETE FROM conversations WHERE user = ?", (user,))
        return cur.rowcount

    # ------------------------------------------------------------------ feedback on answers
    def rate(self, user: str, conv_id: str, turn: int, rating: str | None, question: str, answer: str,
             comment: str | None = None, meta: dict | None = None) -> None:
        """Record (or with rating None, clear) the user's thumbs up or down on the turn-th answer of a conversation."""
        with self._lock, closing(self._connect()) as conn, conn:
            if rating is None:
                conn.execute("DELETE FROM feedback WHERE user = ? AND conversation_id = ? AND turn = ?",
                             (user, conv_id, turn))
                return
            conn.execute(
                "INSERT INTO feedback (user, conversation_id, turn, rating, comment, question, answer, meta, created) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (user, conversation_id, turn) DO UPDATE SET "
                "rating = excluded.rating, comment = excluded.comment, question = excluded.question, "
                "answer = excluded.answer, meta = excluded.meta, created = excluded.created",
                (user, conv_id, turn, rating, (comment or "").strip() or None, question, answer,
                 json.dumps(meta, ensure_ascii=False) if meta else None, time.time()))

    def feedback(self, rating: str | None = None, limit: int = 500) -> list[dict]:
        """Every rating, newest first (for approvers and for exporting candidate test cases)."""
        sql, args = "SELECT * FROM feedback", []
        if rating:
            sql, args = sql + " WHERE rating = ?", [rating]
        sql += " ORDER BY created DESC LIMIT ?"
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, [*args, limit]).fetchall()
        return [{**dict(r), "meta": json.loads(r["meta"]) if r["meta"] else None} for r in rows]
