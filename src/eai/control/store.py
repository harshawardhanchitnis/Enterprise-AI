"""The control store: action requests waiting for a person, their history, and the tool audit log.

An action request is one write an agent wants to make. It moves through:

    pending ──approve──► approved ──(the run continues)──► applied
       ▲  │                 │
       │  └──reject──► rejected
       └────edit────────────┘   an edit changes the payload's hash, so it voids any approval

Every change is an event in the request's history. Every tool call any agent makes, allowed or denied,
is a row in the audit log (with approval tokens reduced to a description, never stored in full there).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from eai.control.approvals import ApprovalError, ApprovalSigner, describe_token, payload_hash

Status = Literal["pending", "approved", "rejected", "applied"]


class ActionRequest(BaseModel):
    id: str
    thread_id: str
    requested_by: str | None = None  # the signed-in user whose run proposed it (None: local, logins off)
    tool: str
    payload: dict
    payload_hash: str
    status: Status
    approved_by: str | None = None
    approved_hash: str | None = None
    reason: str | None = None
    result: dict | None = None
    created_at: str
    updated_at: str

    def public(self) -> dict:
        """What a person or the web page sees (the approval token itself is never shown)."""
        return self.model_dump()


class RequestStateError(ValueError):
    """The request is not in a state that allows this decision (e.g. approving an applied request)."""


class NotAllowed(PermissionError):
    """The decision is not this person's to make (approving a change their own run requested)."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _short(value, chars: int = 300, items: int = 20):
    """An argument as the audit log keeps it: long text and long lists shortened, still valid JSON."""
    if isinstance(value, str) and len(value) > chars:
        return value[:chars] + f"... ({len(value)} characters)"
    if isinstance(value, list) and len(value) > items:
        return [_short(v) for v in value[:items]] + [f"... ({len(value)} items)"]
    if isinstance(value, list):
        return [_short(v) for v in value]
    return value


class ControlStore:
    def __init__(self, path: Path, signer: ApprovalSigner):
        self.path = path
        self.signer = signer
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS requests (
                    n INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, thread_id TEXT NOT NULL,
                    idem_key TEXT UNIQUE, tool TEXT NOT NULL, payload TEXT NOT NULL, payload_hash TEXT NOT NULL,
                    status TEXT NOT NULL, approved_by TEXT, approved_hash TEXT, token TEXT, reason TEXT,
                    result TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS request_events (
                    n INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL, at TEXT NOT NULL,
                    event TEXT NOT NULL, actor TEXT, detail TEXT);
                CREATE TABLE IF NOT EXISTS tool_audit (
                    n INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, thread_id TEXT, role TEXT NOT NULL,
                    tool TEXT NOT NULL, args TEXT NOT NULL, ok INTEGER NOT NULL, code TEXT, ms INTEGER,
                    decided_by TEXT);
                CREATE INDEX IF NOT EXISTS audit_thread ON tool_audit (thread_id, tool);
                CREATE TABLE IF NOT EXISTS runs (
                    thread_id TEXT PRIMARY KEY, username TEXT NOT NULL, roles TEXT NOT NULL, started_at TEXT NOT NULL);
            """)
            if "requested_by" not in {r[1] for r in c.execute("PRAGMA table_info(requests)")}:
                c.execute("ALTER TABLE requests ADD COLUMN requested_by TEXT")

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    # ------------------------------------------------------------------ requests
    @staticmethod
    def _request(r: sqlite3.Row) -> ActionRequest:
        return ActionRequest(id=r["id"], thread_id=r["thread_id"], requested_by=r["requested_by"], tool=r["tool"],
                             payload=json.loads(r["payload"]),
                             payload_hash=r["payload_hash"], status=r["status"], approved_by=r["approved_by"],
                             approved_hash=r["approved_hash"], reason=r["reason"],
                             result=json.loads(r["result"]) if r["result"] else None,
                             created_at=r["created_at"], updated_at=r["updated_at"])

    def _event(self, c: sqlite3.Connection, request_id: str, event: str, actor: str | None, **detail) -> None:
        c.execute("INSERT INTO request_events (request_id, at, event, actor, detail) VALUES (?, ?, ?, ?, ?)",
                  (request_id, _now(), event, actor, json.dumps(detail)))

    def get(self, request_id: str) -> ActionRequest | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
        return self._request(r) if r else None

    def token(self, request_id: str) -> str | None:
        """The approval token, for the run that applies the write; never returned by the API."""
        with self._conn() as c:
            r = c.execute("SELECT token FROM requests WHERE id = ?", (request_id,)).fetchone()
        return r["token"] if r else None

    def list(self, status: str | None = None, thread_id: str | None = None, limit: int = 50) -> list[ActionRequest]:
        sql, args = "SELECT * FROM requests WHERE 1=1", []
        if status:
            sql, args = sql + " AND status = ?", [*args, status]
        if thread_id:
            sql, args = sql + " AND thread_id = ?", [*args, thread_id]
        with self._conn() as c:
            rows = c.execute(sql + " ORDER BY n DESC LIMIT ?", (*args, limit)).fetchall()
        return [self._request(r) for r in rows]

    def history(self, request_id: str) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT at, event, actor, detail FROM request_events WHERE request_id = ? ORDER BY n",
                             (request_id,)).fetchall()
        return [{"at": r["at"], "event": r["event"], "actor": r["actor"], **json.loads(r["detail"] or "{}")} for r in rows]

    def propose(self, thread_id: str, tool: str, payload: dict, key: str, actor: str,
                requested_by: str | None = None) -> ActionRequest:
        """A new request (or the same one again, for the same key: a resumed run does not propose twice)."""
        with self._conn() as c:
            r = c.execute("SELECT * FROM requests WHERE idem_key = ?", (key,)).fetchone()
            if r:
                return self._request(r)
            now, digest = _now(), payload_hash(payload)
            cur = c.execute("INSERT INTO requests (thread_id, idem_key, tool, payload, payload_hash, status, created_at,"
                            " updated_at, requested_by) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?)",
                            (thread_id, key, tool, json.dumps(payload), digest, now, now, requested_by))
            rid = f"APR-{cur.lastrowid:04d}"
            c.execute("UPDATE requests SET id = ? WHERE n = ?", (rid, cur.lastrowid))
            self._event(c, rid, "proposed", actor, payload_hash=digest)
        return self.get(rid)

    def _need(self, request_id: str, allowed: tuple[str, ...]) -> ActionRequest:
        req = self.get(request_id)
        if req is None:
            raise KeyError(f"No request {request_id}.")
        if req.status not in allowed:
            raise RequestStateError(f"{request_id} is {req.status}; this needs it to be {' or '.join(allowed)}.")
        return req

    def approve(self, request_id: str, approver: str) -> ActionRequest:
        """Approve the payload as it is now: the token is bound to its hash. Nobody approves a change their
        own run requested."""
        req = self._need(request_id, ("pending",))
        if req.requested_by and approver == req.requested_by:
            raise NotAllowed(f"{approver} started the run that requested {request_id}; another approver must "
                             "approve it.")
        token = self.signer.sign(req.payload_hash, approver, request_id)
        with self._conn() as c:
            c.execute("UPDATE requests SET status = 'approved', approved_by = ?, approved_hash = ?, token = ?, "
                      "updated_at = ? WHERE id = ?", (approver, req.payload_hash, token, _now(), request_id))
            self._event(c, request_id, "approved", approver, payload_hash=req.payload_hash)
        return self.get(request_id)

    def edit(self, request_id: str, payload: dict, editor: str) -> ActionRequest:
        """Change the payload. Its hash changes, so an existing approval no longer holds and is cleared."""
        req = self._need(request_id, ("pending", "approved"))
        digest = payload_hash(payload)
        if digest == req.payload_hash:
            return req
        with self._conn() as c:
            c.execute("UPDATE requests SET payload = ?, payload_hash = ?, status = 'pending', approved_by = NULL, "
                      "approved_hash = NULL, token = NULL, updated_at = ? WHERE id = ?",
                      (json.dumps(payload), digest, _now(), request_id))
            self._event(c, request_id, "edited", editor, old_hash=req.payload_hash, new_hash=digest)
            if req.status == "approved":
                self._event(c, request_id, "approval_voided", editor, approved_by=req.approved_by,
                            approved_hash=req.approved_hash, reason="the payload changed after approval")
        return self.get(request_id)

    def reject(self, request_id: str, approver: str, reason: str) -> ActionRequest:
        self._need(request_id, ("pending", "approved"))
        with self._conn() as c:
            c.execute("UPDATE requests SET status = 'rejected', reason = ?, token = NULL, updated_at = ? WHERE id = ?",
                      (reason, _now(), request_id))
            self._event(c, request_id, "rejected", approver, reason=reason)
        return self.get(request_id)

    def check(self, request_id: str) -> str:
        """The token for an approved request, verified against the payload as stored now. A request whose
        payload no longer matches its approval goes back to pending (and the history says why)."""
        req = self._need(request_id, ("approved",))
        token = self.token(request_id)
        try:
            self.signer.verify(token, req.payload, request_id)
        except ApprovalError as exc:
            with self._conn() as c:
                c.execute("UPDATE requests SET status = 'pending', token = NULL, updated_at = ? WHERE id = ?",
                          (_now(), request_id))
                self._event(c, request_id, "approval_refused", "control", code=exc.code, message=str(exc))
            raise
        return token

    def applied(self, request_id: str, result: dict) -> ActionRequest:
        with self._conn() as c:
            c.execute("UPDATE requests SET status = 'applied', result = ?, token = NULL, updated_at = ? WHERE id = ?",
                      (json.dumps(result), _now(), request_id))
            self._event(c, request_id, "applied", "action-agent", result_id=result.get("id"))
        return self.get(request_id)

    def refused(self, request_id: str, error: dict) -> ActionRequest:
        """The tool refused the approved write: back to pending, so a person can look again."""
        with self._conn() as c:
            c.execute("UPDATE requests SET status = 'pending', token = NULL, updated_at = ? WHERE id = ?",
                      (_now(), request_id))
            self._event(c, request_id, "write_refused", "change-desk", **{k: error.get(k) for k in ("code", "message")})
        return self.get(request_id)

    # ------------------------------------------------------------------ who started a run
    def record_run(self, thread_id: str, username: str, roles: list[str]) -> None:
        with self._conn() as c:
            c.execute("INSERT OR IGNORE INTO runs VALUES (?, ?, ?, ?)", (thread_id, username, json.dumps(roles), _now()))

    def threads_of(self, username: str) -> list[str]:
        with self._conn() as c:
            return [r["thread_id"] for r in c.execute("SELECT thread_id FROM runs WHERE username = ?", (username,))]

    def forget_runs(self, username: str) -> int:
        """Drop the record of which runs the user started ("forget me"); approvals and the audit log stay."""
        with self._conn() as c:
            return c.execute("DELETE FROM runs WHERE username = ?", (username,)).rowcount

    def run_user(self, thread_id: str) -> tuple[str, list[str]] | None:
        """The signed-in user who started the run and their roles then; None for a local run (logins off)."""
        with self._conn() as c:
            r = c.execute("SELECT username, roles FROM runs WHERE thread_id = ?", (thread_id,)).fetchone()
        return (r["username"], json.loads(r["roles"])) if r else None

    # ------------------------------------------------------------------ audit log
    def audit(self, thread_id: str | None, role: str, tool: str, args: dict, ok: bool, code: str | None, ms: int,
              decided_by: str | None = None) -> None:
        safe = {k: (describe_token(v) if k == "approval" else _short(v)) for k, v in args.items()}
        with self._conn() as c:
            c.execute("INSERT INTO tool_audit (at, thread_id, role, tool, args, ok, code, ms, decided_by) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (_now(), thread_id, role, tool, json.dumps(safe, default=str), int(ok), code, ms, decided_by))

    def tool_calls(self, thread_id: str, tool: str | None = None, allowed_only: bool = True) -> int:
        sql, args = "SELECT COUNT(*) FROM tool_audit WHERE thread_id = ?", [thread_id]
        if tool:
            sql, args = sql + " AND tool = ?", [*args, tool]
        if allowed_only:
            sql += " AND (decided_by IS NULL)"
        with self._conn() as c:
            return c.execute(sql, args).fetchone()[0]

    def audit_log(self, thread_id: str | None = None, limit: int = 200) -> list[dict]:
        sql, args = "SELECT * FROM tool_audit", []
        if thread_id:
            sql, args = sql + " WHERE thread_id = ?", [thread_id]
        with self._conn() as c:
            rows = c.execute(sql + " ORDER BY n DESC LIMIT ?", (*args, limit)).fetchall()
        return [{"at": r["at"], "thread_id": r["thread_id"], "role": r["role"], "tool": r["tool"],
                 "args": json.loads(r["args"]), "ok": bool(r["ok"]),
                 "code": r["code"], "ms": r["ms"], "denied_by": r["decided_by"]} for r in rows]
