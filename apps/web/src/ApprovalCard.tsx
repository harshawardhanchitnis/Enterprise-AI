// The approval gate: what the Action agent wants to write, waiting for a person. Approving binds the
// approval to the payload's hash; any edit changes the hash and voids it; the run continues only when
// the request is approved (the ticket is filed) or rejected (nothing is written).

import { useEffect, useState } from "react";
import {
  type ActionRequest,
  type TicketPayload,
  type User,
  approveRequest,
  editRequest,
  fetchApproval,
  rejectRequest,
} from "./api";

const APPROVER = "eai.approver.name";
const EVENT_TEXT: Record<string, string> = {
  proposed: "proposed",
  approved: "approved",
  edited: "edited the ticket",
  approval_voided: "approval voided: the ticket changed after it was approved",
  rejected: "rejected",
  applied: "filed the ticket",
  approval_refused: "approval refused when filing",
  write_refused: "the tracker refused the write",
};

function savedName(): string {
  try {
    return localStorage.getItem(APPROVER) ?? "";
  } catch {
    return "";
  }
}

export function ApprovalCard({
  user, requestId, version, canContinue, onContinue,
}: { user: User | null; requestId: string; version: number; canContinue: boolean; onContinue: () => void }) {
  const [req, setReq] = useState<ActionRequest | null>(null);
  const [by, setBy] = useState(savedName);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<TicketPayload | null>(null);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    fetchApproval(requestId).then(setReq).catch((e) => setError(String(e.message ?? e)));
  }, [requestId, version]);

  async function act(fn: () => Promise<ActionRequest>) {
    setBusy(true);
    setError(null);
    try {
      try {
        localStorage.setItem(APPROVER, by);
      } catch {
        /* private mode */
      }
      setReq(await fn());
      setEditing(false);
    } catch (e) {
      setError(String((e as Error).message ?? e));
    } finally {
      setBusy(false);
    }
  }

  if (!req) return error ? <p className="note error">{error}</p> : null;
  // Signed in: the login decides who acts, and the roles decide what they may do. Logins off: a typed name.
  const who = user ? user.username : by.trim() || "local approver";
  const approver = !user || user.roles.includes("approver");
  const ownRun = !!user && req.requested_by === user.username;
  const mayApprove = approver && !ownRun;
  const mayEdit = approver || ownRun;
  const open = req.status === "pending" || req.status === "approved";
  const payload = editing && draft ? draft : req.payload;

  return (
    <div className={`card approval ${req.status}`}>
      <h3>
        Approval needed: {req.id} <span className={`badge status-${req.status}`}>{req.status}</span>
        <span className="how">{req.tool} · payload {req.payload_hash.slice(0, 12)}…</span>
      </h3>
      {req.status === "approved" && (
        <p className="hint">
          Approved by <b>{req.approved_by}</b> for exactly this payload. Any edit now voids the approval.
        </p>
      )}
      {req.status === "pending" && <p className="hint">The run is paused until a person approves, edits or rejects this ticket.</p>}

      {editing && draft ? (
        <div className="ticket-form">
          <label>Title<input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} /></label>
          <label>Summary<textarea rows={5} value={draft.summary} onChange={(e) => setDraft({ ...draft, summary: e.target.value })} /></label>
          <label>
            Priority
            <select value={draft.priority} onChange={(e) => setDraft({ ...draft, priority: e.target.value as TicketPayload["priority"] })}>
              <option value="low">low</option>
              <option value="medium">medium</option>
              <option value="high">high</option>
            </select>
          </label>
        </div>
      ) : (
        <div className="ticket-view">
          <p><b>{payload.title}</b> <span className="how">{payload.priority} priority</span></p>
          <p className="summary">{payload.summary}</p>
          <p className="hint">{payload.affected.length} affected objects · {payload.evidence.length} cited passages</p>
        </div>
      )}

      {req.requested_by && <p className="hint">Requested by the run of <b>{req.requested_by}</b>.</p>}
      {open && user && ownRun && (
        <p className="hint">This change was requested by your run, so another approver must approve it.</p>
      )}
      {open && user && !approver && !ownRun && <p className="hint">Only an approver can decide this request.</p>}
      {open && (mayApprove || mayEdit) && (
        <div className="approval-actions">
          {user ? (
            <span className="approver">Signed in as <b>{user.display_name}</b></span>
          ) : (
            <label className="approver">
              Your name <input value={by} placeholder="local approver" onChange={(e) => setBy(e.target.value)} />
            </label>
          )}
          {editing ? (
            <>
              <button disabled={busy} onClick={() => draft && act(() => editRequest(req.id, draft, who))}>Save edit</button>
              <button className="secondary" disabled={busy} onClick={() => setEditing(false)}>Cancel</button>
            </>
          ) : (
            <>
              {req.status === "pending" && mayApprove && (
                <button disabled={busy} onClick={() => act(() => approveRequest(req.id, who))}>Approve</button>
              )}
              {mayEdit && (
                <button className="secondary" disabled={busy} onClick={() => { setDraft({ ...req.payload }); setEditing(true); }}>
                  Edit
                </button>
              )}
              {approver && (
                <>
                  <input className="reason" value={reason} placeholder="Reason to reject" onChange={(e) => setReason(e.target.value)} />
                  <button className="danger" disabled={busy || reason.trim().length < 3}
                          onClick={() => act(() => rejectRequest(req.id, reason.trim(), who))}>
                    Reject
                  </button>
                </>
              )}
            </>
          )}
        </div>
      )}
      {(req.status === "approved" || req.status === "rejected") && canContinue && (
        <div className="approval-actions">
          <button onClick={onContinue}>Continue the run</button>
          <span className="hint">{req.status === "approved" ? "The Action agent files the approved ticket." : "The run finishes without a ticket."}</span>
        </div>
      )}
      {error && <p className="note error">{error}</p>}
      {req.history && req.history.length > 0 && (
        <details className="history" open={req.history.some((h) => h.event === "approval_voided")}>
          <summary>History ({req.history.length})</summary>
          <ol>
            {req.history.map((h, i) => (
              <li key={i} className={h.event === "approval_voided" || h.event.endsWith("refused") ? "voided" : ""}>
                <span className="when">{h.at.replace("T", " ").replace("+00:00", " UTC")}</span>{" "}
                <b>{h.actor ?? "system"}</b> {EVENT_TEXT[h.event] ?? h.event}
                {typeof h.new_hash === "string" && <> (payload {String(h.old_hash).slice(0, 8)}… → {h.new_hash.slice(0, 8)}…)</>}
                {typeof h.reason === "string" && h.event !== "approval_voided" && <>: {h.reason}</>}
              </li>
            ))}
          </ol>
        </details>
      )}
    </div>
  );
}
