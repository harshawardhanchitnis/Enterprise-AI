import { useEffect, useState } from "react";
import {
  type MemoryEntry,
  type MemoryKind,
  type MemoryView as View,
  type User,
  decideEntry,
  deleteConversation,
  fetchEntries,
  fetchMemory,
  forgetMe,
  proposeEntry,
  saveProfile,
} from "./api";

/** What the assistant remembers about the signed-in user, the team's glossary and lessons, and "forget me". */
export function MemoryView({ systems, user }: { systems: string[]; user: User | null }) {
  const [view, setView] = useState<View | null>(null);
  const [glossary, setGlossary] = useState<MemoryEntry[]>([]);
  const [lessons, setLessons] = useState<MemoryEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const isApprover = !user || user.roles.includes("approver");
  const mayPropose = !user || user.roles.length > 0;

  async function load() {
    try {
      const [v, g, l] = await Promise.all([fetchMemory(), fetchEntries("glossary"), fetchEntries("lessons")]);
      setView(v);
      setGlossary(g);
      setLessons(l);
      setError(null);
    } catch (err) {
      setError(String((err as Error).message ?? err));
    }
  }
  useEffect(() => {
    load();
  }, []);

  async function run(action: () => Promise<unknown>, done?: string) {
    setNotice(null);
    try {
      await action();
      if (done) setNotice(done);
      setError(null);
      await load();
    } catch (err) {
      setError(String((err as Error).message ?? err));
    }
  }

  if (!view) {
    return (
      <main className="impact memory">
        {error ? <p className="note error">{error}</p> : <p className="hint">Loading memory…</p>}
      </main>
    );
  }

  return (
    <main className="impact memory">
      <p className="hint">
        What the assistant keeps between questions. Memory helps it understand a question; it is never cited as
        evidence. Conversations are kept for {view.retention_days} days. The last {view.window_turns} turns are kept
        word for word; older ones become a short summary.
      </p>
      {error && <p className="note error">{error}</p>}
      {notice && <p className="note">{notice}</p>}

      <ProfileCard key={view.profile.updated_at ?? "none"} view={view} systems={systems}
                   onSave={(p) => run(() => saveProfile(p), "Profile saved.")} />

      <section className="card">
        <h3>Your conversations <span className="how">{view.conversations.length}</span></h3>
        {view.conversations.length === 0 && <p className="hint">None kept yet. Questions on the Ask tab start one.</p>}
        <ul className="mem-list">
          {view.conversations.map((c) => (
            <li key={c.id}>
              <span className="name">{c.title || c.id}</span>
              <span className="how">{c.turns} turn{c.turns === 1 ? "" : "s"} · {c.updated_at.replace("T", " ").slice(0, 16)}</span>
              <button className="link-button" onClick={() => run(() => deleteConversation(c.id), "Conversation deleted.")}>
                Delete
              </button>
            </li>
          ))}
        </ul>
      </section>

      <EntriesCard kind="glossary" title="Team glossary" entries={glossary} user={user} isApprover={isApprover}
                   mayPropose={mayPropose} run={run} />
      <EntriesCard kind="lessons" title="Lessons" entries={lessons} user={user} isApprover={isApprover}
                   mayPropose={mayPropose} run={run} />

      <ForgetCard name={view.user} onForget={() => run(async () => {
        const r = await forgetMe();
        const n = r.removed;
        setNotice(`Forgotten: ${n.profile ? "your profile, " : ""}${n.conversations} conversation(s), ${n.proposals} proposal(s), ` +
                  `${n.agent_runs ?? 0} agent run(s); your name was taken off ${n.anonymised} approved entr${n.anonymised === 1 ? "y" : "ies"}. ` +
                  `Kept: ${r.kept}.`);
      })} />
    </main>
  );
}

function ProfileCard({ view, systems, onSave }: { view: View; systems: string[]; onSave: (p: View["profile"]) => void }) {
  const p = view.profile;
  const [system, setSystem] = useState(p.default_system ?? "");
  const [style, setStyle] = useState(p.answer_style ?? "");
  const [notes, setNotes] = useState((p.notes ?? []).join("\n"));
  return (
    <section className="card">
      <h3>Your profile <span className="how">set by you only; nothing is inferred</span></h3>
      <form className="ticket-form" onSubmit={(e) => {
        e.preventDefault();
        onSave({
          default_system: system || null,
          answer_style: (style || null) as View["profile"]["answer_style"],
          notes: notes.split("\n").map((n) => n.trim()).filter(Boolean).slice(0, 10),
        });
      }}>
        <label>
          Search in this system unless I choose another
          <select value={system} onChange={(e) => setSystem(e.target.value)}>
            <option value="">All systems</option>
            {systems.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </label>
        <label>
          Answers
          <select value={style} onChange={(e) => setStyle(e.target.value)}>
            <option value="">No preference</option>
            <option value="brief">Brief</option>
            <option value="detailed">Detailed</option>
          </select>
        </label>
        <label>
          Notes about you (one per line, up to 10), e.g. "I maintain the owner screens"
          <textarea rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} maxLength={3000} />
        </label>
        <div className="approval-actions">
          <button type="submit">Save profile</button>
        </div>
      </form>
    </section>
  );
}

function EntriesCard({ kind, title, entries, user, isApprover, mayPropose, run }: {
  kind: MemoryKind;
  title: string;
  entries: MemoryEntry[];
  user: User | null;
  isApprover: boolean;
  mayPropose: boolean;
  run: (action: () => Promise<unknown>, done?: string) => Promise<void>;
}) {
  const [term, setTerm] = useState("");
  const [text, setText] = useState("");
  const me = user?.username ?? "local";
  const approved = entries.filter((e) => e.status === "approved");
  const proposed = entries.filter((e) => e.status === "proposed");
  const label = (e: MemoryEntry) => (kind === "glossary" ? <><b>{e.term}</b> = {e.meaning}</> : e.text);

  return (
    <section className="card">
      <h3>{title} <span className="how">used in answers only after an approver approves it</span></h3>
      {approved.length === 0 && <p className="hint">Nothing approved yet.</p>}
      <ul className="mem-list">
        {approved.map((e) => (
          <li key={e.key}>
            <span className="name">{label(e)}</span>
            <span className="how">proposed by {e.proposed_by}, approved by {e.approved_by}</span>
          </li>
        ))}
      </ul>
      {proposed.length > 0 && (
        <>
          <h3 style={{ marginTop: 10 }}>Waiting for approval <span className="badge status-pending">{proposed.length}</span></h3>
          <ul className="mem-list">
            {proposed.map((e) => (
              <li key={e.key}>
                <span className="name">{label(e)}</span>
                <span className="how">proposed by {e.proposed_by}</span>
                {isApprover && e.proposed_by !== me && (
                  <span className="approval-actions inline">
                    <button onClick={() => run(() => decideEntry(kind, e.key, true), "Approved.")}>Approve</button>
                    <button className="danger" onClick={() => run(() => decideEntry(kind, e.key, false), "Rejected.")}>Reject</button>
                  </span>
                )}
                {isApprover && e.proposed_by === me && <span className="how">another approver must decide</span>}
              </li>
            ))}
          </ul>
        </>
      )}
      {mayPropose && (
        <form className="ticket-form" onSubmit={(e) => {
          e.preventDefault();
          const body = kind === "glossary" ? { term, meaning: text } : { text };
          run(() => proposeEntry(kind, body), "Proposed: an approver will see it here.").then(() => { setTerm(""); setText(""); });
        }}>
          {kind === "glossary" ? (
            <div className="mem-row">
              <input placeholder='Term, e.g. "DW"' value={term} onChange={(e) => setTerm(e.target.value)} maxLength={60} />
              <input placeholder="What it means here" value={text} onChange={(e) => setText(e.target.value)} maxLength={300} />
            </div>
          ) : (
            <input placeholder='A lesson, e.g. "Front-desk phone numbers come from v_owner_contacts"' value={text}
                   onChange={(e) => setText(e.target.value)} maxLength={400} />
          )}
          <div className="approval-actions">
            <button type="submit" className="secondary" disabled={!text.trim() || (kind === "glossary" && !term.trim())}>
              Propose
            </button>
          </div>
        </form>
      )}
    </section>
  );
}

function ForgetCard({ name, onForget }: { name: string; onForget: () => void }) {
  const [typed, setTyped] = useState("");
  return (
    <section className="card warn-card">
      <h3>Forget me</h3>
      <p>
        Deletes your profile, your conversations, your agent runs and your proposals still waiting for approval, and
        takes your name ({name}) off approved glossary entries and lessons. The audit log and approval decisions are
        security records and are kept. This cannot be undone.
      </p>
      <div className="approval-actions">
        <input className="reason" placeholder='Type "forget me" to confirm' value={typed} onChange={(e) => setTyped(e.target.value)} />
        <button className="danger" disabled={typed.trim().toLowerCase() !== "forget me"} onClick={() => { setTyped(""); onForget(); }}>
          Forget me
        </button>
      </div>
    </section>
  );
}
