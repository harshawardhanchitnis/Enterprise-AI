"""MCP server change-desk (writes drafts only): change tickets in a mock tracker, kept in SQLite.

Only the Action agent is given this server. It can add a draft and read tickets back; it cannot change,
approve or delete anything (approval by a person comes in Phase 3). An idempotency key makes a repeated
call (a workflow resumed after a crash, say) return the draft it already made instead of a second one.
"""


import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastmcp import FastMCP
from pydantic import BaseModel, Field

from eai.mcp.common import DRAFT_ONLY, READ_ONLY, StrList, fail

Priority = Literal["low", "medium", "high"]
Status = Literal["draft", "approved", "rejected"]


class Ticket(BaseModel):
    id: str
    title: str
    summary: str
    priority: Priority
    status: Status
    affected: list[str] = Field(description="Graph node IDs the change touches")
    evidence: list[str] = Field(description="Passage IDs that support the ticket")
    created_by: str
    created_at: str
    idempotency_key: str | None = None


class ChangeDesk:
    """The mock tracker's storage. Tickets are only ever inserted as drafts."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS tickets (
                n INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, title TEXT NOT NULL, summary TEXT NOT NULL,
                priority TEXT NOT NULL, status TEXT NOT NULL, affected TEXT NOT NULL, evidence TEXT NOT NULL,
                created_by TEXT NOT NULL, created_at TEXT NOT NULL, idempotency_key TEXT UNIQUE)""")

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    @staticmethod
    def _row(r: tuple) -> Ticket:
        return Ticket(id=r[1], title=r[2], summary=r[3], priority=r[4], status=r[5], affected=json.loads(r[6]),
                      evidence=json.loads(r[7]), created_by=r[8], created_at=r[9], idempotency_key=r[10])

    def get(self, ticket_id: str) -> Ticket | None:
        with self._conn() as conn:
            r = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        return self._row(r) if r else None

    def by_key(self, key: str) -> Ticket | None:
        with self._conn() as conn:
            r = conn.execute("SELECT * FROM tickets WHERE idempotency_key = ?", (key,)).fetchone()
        return self._row(r) if r else None

    def recent(self, status: str | None = None, limit: int = 20) -> list[Ticket]:
        sql, args = "SELECT * FROM tickets", []
        if status:
            sql, args = sql + " WHERE status = ?", [status]
        with self._conn() as conn:
            rows = conn.execute(sql + " ORDER BY n DESC LIMIT ?", (*args, limit)).fetchall()
        return [self._row(r) for r in rows]

    def draft(self, title: str, summary: str, priority: str, affected: list[str], evidence: list[str],
              created_by: str, key: str | None = None) -> Ticket:
        if key and (existing := self.by_key(key)):
            return existing
        now = datetime.now(UTC).isoformat(timespec="seconds")
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO tickets (title, summary, priority, status, affected, evidence, created_by, created_at,"
                " idempotency_key) VALUES (?, ?, ?, 'draft', ?, ?, ?, ?, ?)",
                (title, summary, priority, json.dumps(affected), json.dumps(evidence), created_by, now, key))
            ticket_id = f"CHG-{cur.lastrowid:04d}"
            conn.execute("UPDATE tickets SET id = ? WHERE n = ?", (ticket_id, cur.lastrowid))
        return self.get(ticket_id)


def build(desk: ChangeDesk, actor: str = "action-agent", known_passage: Callable[[str], bool] | None = None,
          known_node: Callable[[str], bool] | None = None) -> FastMCP:
    mcp = FastMCP("change-desk", mask_error_details=True, instructions=(
        "A mock change tracker. draft_ticket records a proposed change as a draft for a person to review; "
        "nothing is applied. Cite the passages and graph nodes the change rests on."))

    @mcp.tool(annotations=DRAFT_ONLY)
    def draft_ticket(
        title: Annotated[str, Field(min_length=5, max_length=120)],
        summary: Annotated[str, Field(min_length=20, max_length=4000, description="What should change, why, and what it affects")],
        priority: Priority = "medium",
        affected: Annotated[StrList, Field(max_length=50, description="Graph node IDs the change touches")] = [],  # noqa: B006
        evidence: Annotated[StrList, Field(min_length=1, max_length=50, description="Passage IDs supporting it")] = [],  # noqa: B006
        idempotency_key: Annotated[str | None, Field(max_length=128, description="Same key, same draft")] = None,
    ) -> Ticket:
        """Record a proposed change as a draft ticket. Drafts are never applied automatically."""
        if not evidence:
            fail("no_evidence", "A ticket needs at least one supporting passage ID.", "Cite passages from search.")
        if known_passage is not None and (bad := [e for e in evidence if not known_passage(e)]):
            fail("unknown_evidence", f"Unknown passage IDs: {bad[:5]}.", "Use passage IDs exactly as search returned them.")
        if known_node is not None and (bad := [a for a in affected if not known_node(a)]):
            fail("unknown_node", f"Unknown graph node IDs: {bad[:5]}.", "Use node IDs from knowledge-graph.")
        return desk.draft(title.strip(), summary.strip(), priority, list(dict.fromkeys(affected)),
                          list(dict.fromkeys(evidence)), actor, idempotency_key)

    @mcp.tool(annotations=READ_ONLY)
    def list_tickets(status: Status | None = None, limit: Annotated[int, Field(ge=1, le=100)] = 20) -> list[Ticket]:
        """Tickets in the tracker, newest first."""
        return desk.recent(status, limit)

    @mcp.tool(annotations=READ_ONLY)
    def get_ticket(id: Annotated[str, Field(pattern=r"^CHG-\d{4,}$")]) -> Ticket:
        """One ticket by its ID (CHG-0001)."""
        t = desk.get(id)
        if t is None:
            fail("not_found", f"No ticket {id}.", "List tickets with list_tickets.")
        return t

    return mcp
