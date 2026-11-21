"""MCP server change-desk: change tickets in a mock tracker, kept in SQLite. Every write needs approval.

Only the Action agent holds the write tool, and `file_ticket` files a ticket only with a person's
approval token for exactly that payload (see `eai.control.approvals`). The token is checked here, at the
moment of the write, so an edit after approval, a forged token, a token for another request or an
expired one is refused. Nothing can edit, close or delete a ticket. An idempotency key makes a repeated
call (a workflow resumed after a crash, say) return the ticket it already filed instead of a second one.
"""


import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastmcp import FastMCP
from pydantic import BaseModel, Field

from eai.control.approvals import ApprovalError, ApprovalSigner, payload_hash
from eai.mcp.common import READ_ONLY, WRITE_WITH_APPROVAL, StrList, fail

Priority = Literal["low", "medium", "high"]
Status = Literal["open"]


class TicketPayload(BaseModel):
    """What a person approves, field for field; its hash is what the approval is bound to."""

    title: str = Field(min_length=5, max_length=120)
    summary: str = Field(min_length=20, max_length=4000, description="What should change, why, and what it affects")
    priority: Priority = "medium"
    affected: list[str] = Field(default_factory=list, max_length=50, description="Graph node IDs the change touches")
    evidence: list[str] = Field(min_length=1, max_length=50, description="Passage IDs that support it")


class Ticket(BaseModel):
    id: str
    title: str
    summary: str
    priority: Priority
    status: Status
    affected: list[str]
    evidence: list[str]
    approved_by: str
    approval_hash: str = Field(description="SHA-256 of the approved payload")
    created_by: str
    created_at: str
    idempotency_key: str | None = None


class ChangeDesk:
    """The mock tracker's storage. Tickets are only ever inserted, each with the approval behind it."""

    COLUMNS = ("n", "id", "title", "summary", "priority", "status", "affected", "evidence", "created_by",
               "created_at", "idempotency_key", "approved_by", "approval_hash")

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS tickets (
                n INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, title TEXT NOT NULL, summary TEXT NOT NULL,
                priority TEXT NOT NULL, status TEXT NOT NULL, affected TEXT NOT NULL, evidence TEXT NOT NULL,
                created_by TEXT NOT NULL, created_at TEXT NOT NULL, idempotency_key TEXT UNIQUE,
                approved_by TEXT, approval_hash TEXT)""")
            have = {r[1] for r in conn.execute("PRAGMA table_info(tickets)")}
            for column in ("approved_by", "approval_hash"):  # a Phase 2 tracker file: add the new columns
                if column not in have:
                    conn.execute(f"ALTER TABLE tickets ADD COLUMN {column} TEXT")

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _row(r: sqlite3.Row) -> Ticket:
        return Ticket(id=r["id"], title=r["title"], summary=r["summary"], priority=r["priority"], status="open",
                      affected=json.loads(r["affected"]), evidence=json.loads(r["evidence"]),
                      approved_by=r["approved_by"] or "(Phase 2 draft, not approved)",
                      approval_hash=r["approval_hash"] or "", created_by=r["created_by"], created_at=r["created_at"],
                      idempotency_key=r["idempotency_key"])

    def get(self, ticket_id: str) -> Ticket | None:
        with self._conn() as conn:
            r = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        return self._row(r) if r else None

    def by_key(self, key: str) -> Ticket | None:
        with self._conn() as conn:
            r = conn.execute("SELECT * FROM tickets WHERE idempotency_key = ?", (key,)).fetchone()
        return self._row(r) if r else None

    def recent(self, limit: int = 20) -> list[Ticket]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM tickets ORDER BY n DESC LIMIT ?", (limit,)).fetchall()
        return [self._row(r) for r in rows]

    def file(self, payload: TicketPayload, approved_by: str, approval_hash: str, created_by: str,
             key: str | None = None) -> Ticket:
        if key and (existing := self.by_key(key)):
            return existing
        now = datetime.now(UTC).isoformat(timespec="seconds")
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO tickets (title, summary, priority, status, affected, evidence, created_by, created_at,"
                " idempotency_key, approved_by, approval_hash) VALUES (?, ?, ?, 'open', ?, ?, ?, ?, ?, ?, ?)",
                (payload.title, payload.summary, payload.priority, json.dumps(payload.affected),
                 json.dumps(payload.evidence), created_by, now, key, approved_by, approval_hash))
            ticket_id = f"CHG-{cur.lastrowid:04d}"
            conn.execute("UPDATE tickets SET id = ? WHERE n = ?", (ticket_id, cur.lastrowid))
        return self.get(ticket_id)


def build(desk: ChangeDesk, signer: ApprovalSigner, actor: str = "action-agent",
          known_passage: Callable[[str], bool] | None = None,
          known_node: Callable[[str], bool] | None = None,
          current_approval: Callable[[str, str, str | None], bool] | None = None) -> FastMCP:
    mcp = FastMCP("change-desk", mask_error_details=True, instructions=(
        "A mock change tracker. file_ticket files a change ticket, and only with a person's approval token "
        "for exactly that payload; agents cannot approve. Cite the passages and graph nodes the change rests on."))

    @mcp.tool(annotations=WRITE_WITH_APPROVAL)
    def file_ticket(
        title: Annotated[str, Field(min_length=5, max_length=120)],
        summary: Annotated[str, Field(min_length=20, max_length=4000, description="What should change, why, and what it affects")],
        approval: Annotated[str, Field(min_length=1, max_length=2000, description="A person's approval token for this exact payload")],
        priority: Priority = "medium",
        affected: Annotated[StrList, Field(max_length=50, description="Graph node IDs the change touches")] = [],  # noqa: B006
        evidence: Annotated[StrList, Field(min_length=1, max_length=50, description="Passage IDs supporting it")] = [],  # noqa: B006
        idempotency_key: Annotated[str | None, Field(max_length=128, description="Same key, same ticket")] = None,
    ) -> Ticket:
        """File an approved change ticket. The approval must be for this exact payload: any edit voids it."""
        payload = TicketPayload(title=title, summary=summary, priority=priority, affected=affected, evidence=evidence)
        try:
            claims = signer.verify(approval, payload.model_dump())
            if current_approval and not current_approval(claims["req"], approval, idempotency_key):
                raise ApprovalError("approval_voided", "This approval is no longer current for the request.")
        except ApprovalError as exc:
            fail(exc.code, str(exc), "Ask a person to approve the payload as it is now.")
        if known_passage is not None and (bad := [e for e in evidence if not known_passage(e)]):
            fail("unknown_evidence", f"Unknown passage IDs: {bad[:5]}.", "Use passage IDs exactly as search returned them.")
        if known_node is not None and (bad := [a for a in affected if not known_node(a)]):
            fail("unknown_node", f"Unknown graph node IDs: {bad[:5]}.", "Use node IDs from knowledge-graph.")
        return desk.file(payload, claims["by"], payload_hash(payload.model_dump()), actor, idempotency_key)

    @mcp.tool(annotations=READ_ONLY)
    def list_tickets(limit: Annotated[int, Field(ge=1, le=100)] = 20) -> list[Ticket]:
        """Tickets in the tracker, newest first."""
        return desk.recent(limit)

    @mcp.tool(annotations=READ_ONLY)
    def get_ticket(id: Annotated[str, Field(pattern=r"^CHG-\d{4,}$")]) -> Ticket:
        """One ticket by its ID (CHG-0001)."""
        t = desk.get(id)
        if t is None:
            fail("not_found", f"No ticket {id}.", "List tickets with list_tickets.")
        return t

    return mcp
