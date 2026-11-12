"""Phase 3 memory, kept in a LangGraph store (SQLite locally, PostgreSQL in Docker).

  ("profile", user)          what the user told the assistant about themselves: a default system, how
                             long answers should be, short notes. Set by the user only; nothing inferred.
  ("conversations", user)    each conversation's last turns, verbatim, and a running summary of the
                             older ones (extractive: the earlier questions and the first line of each
                             answer, so it costs no model call). Kept for `retention_days`.
  ("glossary",)              team terms and what they mean, e.g. "DW" -> the WideWorldImportersDW warehouse.
  ("lessons",)               short lessons, e.g. "front-desk phone numbers come from v_owner_contacts".
                             Glossary entries and lessons are proposed by anyone and used only after an
                             approver approves them.

What memory adds to an answer is labelled as background, never as evidence: claims still need citations.
`forget(user)` deletes the user's profile, conversations and unapproved proposals, and takes their name
off approved entries. See docs/memory-policy.md.
"""

from __future__ import annotations

import re
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

LOCAL_USER = "local"  # the user when logins are off
STYLES = ("brief", "detailed")
WORD = re.compile(r"[A-Za-z][A-Za-z0-9_.]*")
FOLLOW_UP = re.compile(r"\b(it|its|this|that|these|those|they|them|their|the same|there)\b", re.I)
SUBJECT = re.compile(r"`([^`]{2,80})`|\b([A-Za-z_][\w]*\.[A-Za-z_][\w.]*)\b|\b([A-Z][A-Za-z0-9]+(?:[A-Z][A-Za-z0-9]+)+)\b")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _slug(term: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", term.lower()).strip("-")[:80] or uuid.uuid4().hex[:8]


@dataclass
class MemoryContext:
    """What memory contributes to one question."""

    history: list[dict] = field(default_factory=list)  # the last turns, as chat messages
    summary: str = ""
    profile: dict = field(default_factory=dict)
    glossary: list[dict] = field(default_factory=list)
    lessons: list[dict] = field(default_factory=list)
    search_terms: list[str] = field(default_factory=list)  # added to the retrieval query

    def background(self) -> str:
        """The background block for a prompt: what memory knows, labelled as such."""
        parts = []
        if self.summary:
            parts.append("Earlier in this conversation (summary):\n" + self.summary)
        p = self.profile
        about = []
        if p.get("default_system"):
            about.append(f"usually works on the {p['default_system']} system")
        if p.get("answer_style"):
            about.append(f"prefers {p['answer_style']} answers")
        about += [n for n in p.get("notes", [])][:5]
        if about:
            parts.append("About the user (from their own profile): " + "; ".join(about) + ".")
        if self.glossary:
            parts.append("Team glossary (approved): " + "; ".join(f"{g['term']} = {g['meaning']}" for g in self.glossary))
        if self.lessons:
            parts.append("Lessons the team approved:\n" + "\n".join(f"- {lesson['text']}" for lesson in self.lessons))
        return "\n\n".join(parts)

    def used(self) -> dict:
        return {"summary": bool(self.summary), "turns": len(self.history) // 2, "profile": bool(self.profile),
                "glossary": [g["term"] for g in self.glossary], "lessons": len(self.lessons),
                "search_terms": self.search_terms}


class MemoryService:
    def __init__(self, store, window_turns: int = 3, retention_days: int = 30, max_turns_kept: int = 50):
        self.store = store
        self.window = window_turns
        self.retention = timedelta(days=retention_days)
        self.max_turns = max_turns_kept

    # ------------------------------------------------------------------ profile
    def profile(self, user: str) -> dict:
        item = self.store.get(("profile", user), "profile")
        return dict(item.value) if item else {}

    def set_profile(self, user: str, default_system: str | None = None, answer_style: str | None = None,
                    notes: list[str] | None = None) -> dict:
        if answer_style is not None and answer_style not in STYLES:
            raise ValueError(f"answer_style must be one of {STYLES}")
        value = {"default_system": default_system or None, "answer_style": answer_style or None,
                 "notes": [n.strip()[:300] for n in (notes or []) if n.strip()][:10], "updated_at": _now()}
        self.store.put(("profile", user), "profile", value)
        return value

    # ------------------------------------------------------------------ conversations
    def new_conversation(self) -> str:
        return uuid.uuid4().hex[:16]

    def conversation(self, user: str, conv_id: str) -> dict | None:
        item = self.store.get(("conversations", user), conv_id)
        if item is None:
            return None
        value = dict(item.value)
        if datetime.fromisoformat(value["updated_at"]) < datetime.now(UTC) - self.retention:
            self.store.delete(("conversations", user), conv_id)  # past the retention period
            return None
        return value

    def conversations(self, user: str) -> list[dict]:
        out = []
        for item in self.store.search(("conversations", user), limit=200):
            v = self.conversation(user, item.key)
            if v:
                out.append({"id": item.key, "title": v.get("title"), "turns": len(v["turns"]) + v.get("folded", 0),
                            "updated_at": v["updated_at"]})
        return sorted(out, key=lambda c: c["updated_at"], reverse=True)

    def sweep(self) -> int:
        """Delete every user's conversations past the retention period (run at start-up)."""
        cutoff, gone = datetime.now(UTC) - self.retention, 0
        for item in self.store.search(("conversations",), limit=100000):
            if datetime.fromisoformat(item.value["updated_at"]) < cutoff:
                self.store.delete(item.namespace, item.key)
                gone += 1
        return gone

    def delete_conversation(self, user: str, conv_id: str) -> None:
        self.store.delete(("conversations", user), conv_id)

    def remember_turn(self, user: str, conv_id: str, question: str, answer: str) -> None:
        """Keep the turn; fold the oldest turns beyond the window into the running summary."""
        conv = self.conversation(user, conv_id) or {"turns": [], "summary": "", "folded": 0, "title": question[:80]}
        conv["turns"].append({"q": question[:2000], "a": answer[:4000], "at": _now()})
        while len(conv["turns"]) > self.window:
            old = conv["turns"].pop(0)
            first = next((ln.strip() for ln in old["a"].splitlines() if ln.strip() and not ln.lower().startswith("sources")), "")
            line = f"- Asked: {old['q'][:200]} | Answer began: {first[:240]}"
            conv["summary"] = "\n".join([*conv["summary"].splitlines(), line][-12:])
            conv["folded"] = conv.get("folded", 0) + 1
        conv["updated_at"] = _now()
        self.store.put(("conversations", user), conv_id, conv)

    # ------------------------------------------------------------------ glossary and lessons
    def _propose(self, ns: str, key: str, value: dict, user: str) -> dict:
        existing = self.store.get((ns,), key)
        if existing and existing.value.get("status") == "approved":
            raise ValueError(f"'{key}' is already approved; an approver can replace it.")
        value = {**value, "status": "proposed", "proposed_by": user, "approved_by": None, "at": _now()}
        self.store.put((ns,), key, value)
        return {"key": key, **value}

    def _decide(self, ns: str, key: str, approver: str, approve: bool) -> dict:
        item = self.store.get((ns,), key)
        if item is None:
            raise KeyError(f"No {ns} entry '{key}'.")
        if approve and item.value.get("proposed_by") == approver:
            raise PermissionError("Another approver must approve an entry you proposed.")
        if not approve:
            self.store.delete((ns,), key)
            return {"key": key, "status": "rejected"}
        value = {**item.value, "status": "approved", "approved_by": approver, "at": _now()}
        self.store.put((ns,), key, value)
        return {"key": key, **value}

    def _list(self, ns: str, status: str | None = None) -> list[dict]:
        items = [{"key": i.key, **i.value} for i in self.store.search((ns,), limit=500)]
        return [i for i in items if not status or i.get("status") == status]

    def propose_term(self, term: str, meaning: str, user: str) -> dict:
        term, meaning = term.strip(), meaning.strip()
        if not (1 <= len(term) <= 60 and 3 <= len(meaning) <= 300):
            raise ValueError("A term is 1-60 characters; its meaning 3-300.")
        return self._propose("glossary", _slug(term), {"term": term, "meaning": meaning}, user)

    def propose_lesson(self, text: str, user: str) -> dict:
        text = text.strip()
        if not 10 <= len(text) <= 400:
            raise ValueError("A lesson is 10-400 characters.")
        return self._propose("lessons", _slug(text[:40]) + "-" + uuid.uuid4().hex[:4], {"text": text}, user)

    def decide_term(self, key: str, approver: str, approve: bool = True) -> dict:
        return self._decide("glossary", key, approver, approve)

    def decide_lesson(self, key: str, approver: str, approve: bool = True) -> dict:
        return self._decide("lessons", key, approver, approve)

    def glossary(self, status: str | None = None) -> list[dict]:
        return self._list("glossary", status)

    def lessons(self, status: str | None = None) -> list[dict]:
        return self._list("lessons", status)

    # ------------------------------------------------------------------ use in an answer
    def context(self, user: str, question: str, conv_id: str | None = None) -> MemoryContext:
        ctx = MemoryContext(profile={k: v for k, v in self.profile(user).items() if k != "updated_at" and v})
        conv = self.conversation(user, conv_id) if conv_id else None
        if conv:
            ctx.summary = conv.get("summary", "")
            for t in conv["turns"][-self.window:]:
                ctx.history += [{"role": "user", "content": t["q"]}, {"role": "assistant", "content": t["a"]}]
            if FOLLOW_UP.search(question) or len(WORD.findall(question)) <= 6:
                # a follow-up ("what breaks if I rename it?"): carry the subjects of the earlier questions and of
                # the last answer's opening (where it names the view or class it found), the most recent last
                last = conv["turns"][-1]["a"][:600] if conv["turns"] else ""
                earlier = " ".join([conv.get("summary", ""), *(t["q"] for t in conv["turns"]), last])
                subjects = [next(g for g in m.groups() if g) for m in SUBJECT.finditer(earlier)]
                ctx.search_terms = list(dict.fromkeys(s for s in subjects if s.lower() not in question.lower()))[-4:]
        words = {w.lower() for w in WORD.findall(question)}
        q = question.lower()
        for g in self.glossary("approved"):
            if g["term"].lower() in words or (" " in g["term"] and g["term"].lower() in q):
                ctx.glossary.append({"term": g["term"], "meaning": g["meaning"]})
                ctx.search_terms.append(g["meaning"])
        for lesson in self.lessons("approved"):
            overlap = {w.lower() for w in WORD.findall(lesson["text"]) if len(w) > 3} & words
            if len(overlap) >= 2:
                ctx.lessons.append({"text": lesson["text"]})
        ctx.lessons = ctx.lessons[:3]
        return ctx

    # ------------------------------------------------------------------ forget me
    def forget(self, user: str) -> dict:
        """Delete what memory holds about the user; returns what was removed."""
        removed = {"profile": 0, "conversations": 0, "proposals": 0, "anonymised": 0}
        if self.store.get(("profile", user), "profile"):
            self.store.delete(("profile", user), "profile")
            removed["profile"] = 1
        for item in self.store.search(("conversations", user), limit=1000):
            self.store.delete(("conversations", user), item.key)
            removed["conversations"] += 1
        for ns in ("glossary", "lessons"):
            for item in self.store.search((ns,), limit=1000):
                v = dict(item.value)
                if v.get("proposed_by") == user and v.get("status") != "approved":
                    self.store.delete((ns,), item.key)
                    removed["proposals"] += 1
                elif user in (v.get("proposed_by"), v.get("approved_by")):
                    v["proposed_by"] = "(forgotten user)" if v.get("proposed_by") == user else v.get("proposed_by")
                    v["approved_by"] = "(forgotten user)" if v.get("approved_by") == user else v.get("approved_by")
                    self.store.put((ns,), item.key, v)
                    removed["anonymised"] += 1
        return removed


@contextmanager
def open_store(url: str):
    """sqlite:///path (local), postgresql://... (Docker), or memory (tests)."""
    if url == "memory":
        from langgraph.store.memory import InMemoryStore

        yield InMemoryStore()
    elif url.startswith("sqlite:///"):
        from langgraph.store.sqlite import SqliteStore

        path = Path(url.removeprefix("sqlite:///"))
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        store = SqliteStore(conn)
        store.setup()
        try:
            yield store
        finally:
            conn.close()
    elif url.startswith(("postgresql", "postgres:")):
        from langgraph.store.postgres import PostgresStore

        with PostgresStore.from_conn_string(url.replace("+psycopg", "", 1)) as store:
            store.setup()
            yield store
    else:
        raise ValueError(f"Unsupported memory store '{url}': use sqlite:///..., postgresql://... or memory.")
