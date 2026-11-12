// The agent team, live: the supervisor's plan, each specialist's tool calls as they run, the checks
// between the graph and the database, replans, the verifier's verdict and the cited answer.
// Every node is checkpointed on the server, so a stopped run (Stop, a closed tab, a crash) resumes
// from its last finished step with the same thread ID.

import { useEffect, useRef, useState } from "react";
import { Answer } from "./Answer";
import { ApprovalCard } from "./ApprovalCard";
import {
  type AgentAnswer,
  type Contradiction,
  type Evidence,
  type Finding,
  type PlanStep,
  type Rejection,
  type Ticket,
  type ToolEvent,
  type User,
  fetchAgentState,
  resumeAgent,
  streamAgent,
} from "./api";

const ROLE: Record<string, string> = {
  code_analyst: "Code Analyst",
  data_analyst: "Data & BI Analyst",
  impact_analyst: "Impact Analyst",
};
const KIND: Record<string, string> = {
  missing_in_db: "In the graph, not in the database",
  missing_in_graph: "In the database, not in the graph",
  not_in_sandbox: "The database does not hold this system",
};
const EXAMPLES = [
  "If I rename owners.telephone, what breaks across SQL, code and Power BI, and how many owners have a telephone on file?",
  "How many visits are there per month in the sample data, and which Power BI visuals show visits per month?",
  "Where is the owner search by last name implemented, and which repository method does it call?",
  "Query the sample database for how many rows Sales.Customers has, and list the stored procedures that read that table.",
];
const SAVED_THREAD = "eai.agent.thread";

interface ToolRow extends Partial<ToolEvent> {
  tool: string;
  args: Record<string, unknown>;
  pending?: boolean;
}
interface StepView extends PlanStep {
  running?: boolean;
  tools: ToolRow[];
  finding?: Finding;
}
interface Replan {
  reason: string[];
  added: PlanStep[];
  dropped: string[];
  how: string;
}
interface Verification {
  passed: boolean;
  problems: string[];
  checked_by: string[];
  revise: boolean;
}
interface Run {
  threadId?: string;
  question: string;
  steps: StepView[];
  planSource?: string;
  rationale?: string;
  contradictions: Contradiction[];
  replans: Replan[];
  verifications: Verification[];
  answer?: AgentAnswer;
  ticket?: Ticket | Rejection | { error: unknown } | null;
  approvalId?: string;
  approvalVersion: number; // bumped on every approval event, so the card reloads the request
  paused?: boolean;
  phase: string;
  running: boolean;
  next?: string[];
  error?: string;
  startedAt: number;
  seconds?: number;
}

const newRun = (question: string): Run => ({
  question, steps: [], contradictions: [], replans: [], verifications: [], phase: "Planning…", running: true,
  startedAt: Date.now(), approvalVersion: 0,
});

function updateStep(run: Run, id: string, patch: (s: StepView) => Partial<StepView>): StepView[] {
  return run.steps.map((s) => (s.id === id ? { ...s, ...patch(s) } : s));
}

/** One streamed event applied to the run, mirroring what the server's graph did. */
function apply(run: Run, event: string, d: any): Run {
  switch (event) {
    case "start":
      return { ...run, threadId: d.thread_id, phase: d.resumed ? `Resuming at ${d.next.join(", ")}…` : "Planning…" };
    case "plan":
      return { ...run, steps: d.steps.map((s: PlanStep) => ({ ...s, tools: [] })), planSource: d.source,
               rationale: d.rationale, phase: "Plan ready" };
    case "step":
      return { ...run, steps: updateStep(run, d.step, () => ({ running: true })),
               phase: `${ROLE[d.agent] ?? d.agent} is working on ${d.step}…` };
    case "tool_call":
      return { ...run, steps: updateStep(run, d.step, (s) => ({ tools: [...s.tools, { tool: d.tool, args: d.args, pending: true }] })) };
    case "tool_result":
      return { ...run, steps: updateStep(run, d.step, (s) => {
        const tools = [...s.tools];
        const i = tools.map((t) => t.pending && t.tool === d.tool).lastIndexOf(true);
        if (i >= 0) tools[i] = { ...d, pending: false };
        else tools.push({ ...d, pending: false });
        return { tools };
      }) };
    case "finding":
      return { ...run, steps: updateStep(run, d.step, () => ({ finding: d, running: false, status: "done" })) };
    case "contradiction":
      return { ...run, contradictions: [...run.contradictions, d], phase: "The graph and the database disagree" };
    case "replan": {
      const dropped = new Set<string>(d.dropped);
      const done = run.steps.filter((s) => s.status !== "pending");
      const added = d.added.map((s: PlanStep) => ({ ...s, tools: [] }));
      const rest = run.steps.filter((s) => s.status === "pending" && !dropped.has(s.id));
      const gone = run.steps.filter((s) => dropped.has(s.id)).map((s) => ({ ...s, status: "dropped" as const }));
      return { ...run, steps: [...done.filter((s) => !dropped.has(s.id)), ...added, ...rest, ...gone],
               replans: [...run.replans, d], phase: "Replanned" };
    }
    case "node_done": {
      const pending = run.steps.some((s) => s.status === "pending");
      if ((d.node === "check" || d.node === "replan") && !pending) return { ...run, phase: "Writing the answer…" };
      if (d.node === "synthesize") return { ...run, phase: "Verifying…" };
      return run;
    }
    case "draft":
      return { ...run, phase: d.revision ? "Revising the answer…" : "Verifying…" };
    case "verify":
      return { ...run, verifications: [...run.verifications, d],
               phase: d.passed ? "Verified" : d.revise ? "Sent back for one revision…" : "Not verified" };
    case "approval":
      return { ...run, approvalId: d.id, approvalVersion: run.approvalVersion + 1, phase: "Ticket proposed: waiting for a person" };
    case "approval_required":
      return { ...run, approvalId: d.request_id, paused: true, approvalVersion: run.approvalVersion + 1,
               phase: "Paused: a person must approve, edit or reject the ticket" };
    case "approval_waiting":
      return { ...run, approvalVersion: run.approvalVersion + 1, phase: "Still waiting: the ticket is not approved" };
    case "approval_refused":
      return { ...run, approvalVersion: run.approvalVersion + 1, phase: `Approval refused: ${d.message ?? d.code}` };
    case "ticket":
      return { ...run, ticket: d, paused: false, approvalVersion: run.approvalVersion + 1 };
    case "answer":
      return { ...run, answer: d, ticket: d.ticket ?? run.ticket };
    case "guard":
      return d.blocked ? { ...run, phase: "Refused by the input guard" } : run;
    case "done":
      if (d.blocked)
        return { ...run, running: false, error: d.message, phase: "Refused by the input guard", next: [],
                 seconds: (Date.now() - run.startedAt) / 1000 };
      if (d.waiting_for_approval)
        return { ...run, running: false, paused: true, next: d.next ?? ["await_approval"],
                 phase: "Paused: a person must approve, edit or reject the ticket",
                 seconds: (Date.now() - run.startedAt) / 1000 };
      return { ...run, running: false, answer: run.answer ?? d.answer ?? undefined, next: [], paused: false,
               phase: d.already_finished ? "Already finished" : run.answer?.verified === false ? "Finished, not verified" : "Finished",
               seconds: (Date.now() - run.startedAt) / 1000 };
    case "error":
      return { ...run, running: false, error: d.message, phase: "Stopped by an error" };
    default:
      return run;
  }
}

/** A saved run (from its checkpoints) as the page shows it. */
async function loadRun(threadId: string): Promise<Run> {
  const s = await fetchAgentState(threadId);
  const steps: StepView[] = (s.plan ?? []).map((p) => ({
    ...p,
    tools: s.tool_events.filter((e) => e.step === p.id),
    finding: s.findings.find((f) => f.step === p.id),
  }));
  const next = s.next ?? [];
  // replans are in the trace: "r1.1 impact_analyst: goal" per added step
  const replans: Replan[] = (s.trace ?? []).filter((t) => t.node === "replan").map((t: any) => ({
    reason: t.because ?? [], dropped: t.dropped ?? [], how: t.how ?? "",
    added: (t.added ?? []).map((line: string) => {
      const [head, ...goal] = line.split(": ");
      const [id, agent] = head.split(" ");
      return { id, agent, goal: goal.join(": "), status: "pending" } as PlanStep;
    }),
  }));
  return {
    threadId, question: s.question, steps, planSource: s.plan_source, contradictions: s.contradictions ?? [],
    replans, verifications: [], answer: s.answer ?? undefined, ticket: s.ticket, running: false, next,
    approvalId: s.approval?.request_id, approvalVersion: 0, paused: next.includes("await_approval"),
    phase: next.includes("await_approval") ? "Paused: a person must approve, edit or reject the ticket"
      : next.length ? `Stopped before ${next.join(", ")}: resume to continue`
      : s.answer && !s.answer.verified ? "Finished, not verified" : "Finished",
    startedAt: Date.now(),
  };
}

function save(threadId?: string) {
  try {
    if (threadId) localStorage.setItem(SAVED_THREAD, threadId);
  } catch {
    /* private mode: the run is still on the server */
  }
}

export function AgentView({ systems, user, authRequired }: { systems: string[]; user: User | null; authRequired: boolean }) {
  const mayRequest = !authRequired || !!user?.roles.some((r) => r === "developer" || r === "data");
  const [run, setRun] = useState<Run | null>(null);
  const [input, setInput] = useState("");
  const [system, setSystem] = useState("");
  const [allowActions, setAllowActions] = useState(false);
  const [highlight, setHighlight] = useState<string | null>(null);
  const [, tick] = useState(0);
  const abortRef = useRef<AbortController | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    let saved: string | null = null;
    try {
      saved = localStorage.getItem(SAVED_THREAD);
    } catch {
      saved = null;
    }
    if (saved) loadRun(saved).then(setRun).catch(() => undefined);
  }, []);
  useEffect(() => {
    if (!run?.running) return;
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [run?.running]);
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [run?.steps.length, run?.answer, run?.contradictions.length]);

  async function follow(start: (onEvent: (e: string, d: any) => void, signal: AbortSignal) => Promise<void>) {
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      await start((event, data) => {
        setRun((prev) => (prev ? apply(prev, event, data) : prev));
        if (event === "start") save(data.thread_id);
      }, controller.signal);
      setRun((prev) => (prev && prev.running ? { ...prev, running: false } : prev));
    } catch (err) {
      if ((err as Error).name !== "AbortError") setRun((prev) => (prev ? { ...prev, running: false, error: String(err) } : prev));
    }
  }

  function ask(question: string) {
    const q = question.trim();
    if (!q || run?.running) return;
    setInput("");
    setHighlight(null);
    setRun(newRun(q));
    follow((onEvent, signal) =>
      streamAgent({ question: q, systems: system ? [system] : undefined, allow_actions: allowActions && mayRequest }, onEvent, signal));
  }

  function stop() {
    abortRef.current?.abort();
    const id = run?.threadId;
    setRun((prev) => (prev ? { ...prev, running: false, phase: "Stopping…" } : prev));
    // The server cancels the run and keeps every finished node; read back where it stopped.
    if (id) setTimeout(() => loadRun(id).then(setRun).catch(() => undefined), 800);
  }

  function resume() {
    if (!run?.threadId || run.running) return;
    const id = run.threadId;
    setRun({ ...run, running: true, error: undefined, phase: "Resuming…", startedAt: Date.now() });
    follow((onEvent, signal) => resumeAgent(id, onEvent, signal));
  }

  const elapsed = run ? (run.running ? (Date.now() - run.startedAt) / 1000 : run.seconds) : undefined;
  const canResume = !!run && !run.running && !!run.threadId && (run.next?.length ?? 0) > 0;

  return (
    <main className="chat-layout">
      <section className="chat">
        <div className="messages agent-run">
          {!run && (
            <div className="empty">
              <h1>Ask the agent team</h1>
              <p>
                A supervisor plans, specialists use the tools (search, the dependency graph, the sample database),
                code checks the graph against the database, and a verifier checks every citation. Try one of these:
              </p>
              <div className="examples">
                {EXAMPLES.map((e) => <button key={e} onClick={() => ask(e)}>{e}</button>)}
              </div>
            </div>
          )}
          {run && (
            <>
              <div className="msg user">{run.question}</div>
              <div className="run-status">
                <span className={`phase ${run.running ? "busy" : ""}`}>{run.phase}</span>
                {elapsed !== undefined && <span className="pill">{elapsed.toFixed(0)} s</span>}
                {run.threadId && <span className="pill" title="Thread ID: resume and state use it">thread {run.threadId}</span>}
              </div>
              {run.steps.length > 0 && (
                <div className="card plan">
                  <h3>
                    Plan <span className="how">{run.planSource}</span>
                  </h3>
                  {run.rationale && <p className="hint">{run.rationale}</p>}
                  <ol className="steps">
                    {run.steps.map((s) => (
                      <li key={s.id} className={`step ${s.running ? "running" : s.status}`}>
                        <div className="step-head">
                          <span className="step-mark" aria-hidden>{s.running ? "◐" : s.status === "done" ? "✓" : s.status === "dropped" ? "✕" : "○"}</span>
                          <span className="step-id">{s.id}</span>
                          <span className="role">{ROLE[s.agent] ?? s.agent}</span>
                          <span className="goal">{s.goal}</span>
                          {s.status === "dropped" && <span className="how">dropped by a replan</span>}
                        </div>
                        {s.tools.length > 0 && (
                          <ul className="tools">
                            {s.tools.map((t, i) => (
                              <li key={i} className={t.pending ? "pending" : t.ok === false ? "failed" : ""}>
                                <code>{t.tool}</code>
                                <span className="args" title={JSON.stringify(t.args)}>{argText(t.args)}</span>
                                <span className="result" title={t.summary}>{t.pending ? "running…" : t.summary}</span>
                                {t.cites && t.cites.length > 0 && (
                                  <span className="cites">{t.cites.length} source{t.cites.length === 1 ? "" : "s"}</span>
                                )}
                                {t.guarded && t.guarded.length > 0 && (
                                  <span className="guarded" title={t.guarded.map((g) => g.detail).join("\n")}>
                                    guard removed {t.guarded.length}
                                  </span>
                                )}
                              </li>
                            ))}
                          </ul>
                        )}
                        {s.finding && (
                          <details className="finding">
                            <summary>Report ({s.finding.how})</summary>
                            <Answer text={s.finding.text} onCite={setHighlight} />
                          </details>
                        )}
                      </li>
                    ))}
                  </ol>
                </div>
              )}
              {run.contradictions.map((c, i) => (
                <div key={i} className="card warn-card">
                  <h3>{KIND[c.kind] ?? c.kind}: <code>{c.subject}</code></h3>
                  <p><b>Graph:</b> {c.graph}</p>
                  <p><b>Database:</b> {c.sandbox}</p>
                </div>
              ))}
              {run.replans.map((r, i) => (
                <div key={i} className="card replan-card">
                  <h3>Replan {i + 1} <span className="how">{r.how}</span></h3>
                  <p>
                    {r.added.length ? `Added ${r.added.map((s) => `${s.id} (${ROLE[s.agent] ?? s.agent})`).join(", ")}` : "No step added"}
                    {r.dropped.length ? `; dropped ${r.dropped.join(", ")}` : ""}.
                  </p>
                </div>
              ))}
              {run.verifications.filter((v) => !v.passed).map((v, i) => (
                <div key={i} className="card warn-card">
                  <h3>Verifier: {v.revise ? "sent back for revision" : "not verified"}</h3>
                  <ul>{v.problems.map((p, j) => <li key={j}>{p}</li>)}</ul>
                </div>
              ))}
              {run.answer && <AnswerCard answer={run.answer} seconds={run.seconds} onCite={setHighlight} />}
              {run.approvalId && (
                <ApprovalCard
                  user={authRequired ? user : null}
                  requestId={run.approvalId}
                  version={run.approvalVersion}
                  canContinue={!run.running && (run.next ?? []).includes("await_approval")}
                  onContinue={resume}
                />
              )}
              {run.ticket && <TicketCard ticket={run.ticket} />}
              {run.error && <p className="note error">{run.error}</p>}
            </>
          )}
          <div ref={endRef} />
        </div>
        <form className="composer" onSubmit={(e) => { e.preventDefault(); ask(input); }}>
          <textarea
            value={input}
            placeholder="Ask about the code, the data, the reports and what a change would break…"
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(input); } }}
            rows={2}
          />
          <div className="composer-row">
            <div className="composer-options">
              {systems.length > 1 && (
                <label>
                  Search in
                  <select value={system} onChange={(e) => setSystem(e.target.value)}>
                    <option value="">All systems</option>
                    {systems.map((s) => <option key={s} value={s}>{s}</option>)}
                  </select>
                </label>
              )}
              <label title="The Action agent may propose a change ticket. The run pauses until a person approves, edits or rejects it.">
                <input type="checkbox" checked={allowActions && mayRequest} disabled={!mayRequest}
                       onChange={(e) => setAllowActions(e.target.checked)} />
                Allow a change ticket (needs approval){!mayRequest && " · needs the developer or data role"}
              </label>
            </div>
            <div className="composer-actions">
              {canResume && <button type="button" className="secondary" onClick={resume}>Resume</button>}
              {run?.running ? (
                <button type="button" className="stop" onClick={stop}>Stop</button>
              ) : (
                <button type="submit" disabled={!input.trim()}>Ask the team</button>
              )}
            </div>
          </div>
        </form>
      </section>
      <aside className="sources" aria-label="Evidence">
        <EvidencePanel answer={run?.answer} highlight={highlight} running={!!run?.running} />
      </aside>
    </main>
  );
}

function argText(args: Record<string, unknown>): string {
  const main = args.query ?? args.sql ?? args.id ?? args.name ?? "";
  return typeof main === "string" ? main : JSON.stringify(args);
}

function AnswerCard({ answer, seconds, onCite }: { answer: AgentAnswer; seconds?: number; onCite: (h: string) => void }) {
  const llm = answer.llm;
  const cost = llm.calls_with_reported_cost
    ? `reported cost ${llm.reported_cost_total ?? 0}`
    : "no cost information";
  return (
    <div className="msg assistant agent-answer">
      <div className="verdict">
        <span className={`badge ${answer.verified ? "ok" : "bad"}`}>{answer.verified ? "Verified" : "Not verified"}</span>
        <span className="hint">checked by {answer.checked_by.join(" and ")}</span>
      </div>
      {!answer.verified && answer.problems.length > 0 && (
        <ul className="problems">{answer.problems.map((p, i) => <li key={i}>{p}</li>)}</ul>
      )}
      <Answer text={answer.text} onCite={onCite} />
      <p className="meta">
        {llm.model_calls} model calls ({llm.served_by.join(", ") || "rules only"}) · {answer.tool_calls} tool calls ·{" "}
        {cost}
        {llm.calls_without_cost_information > 0 && llm.calls_with_reported_cost > 0 && ` (${llm.calls_without_cost_information} without cost information)`}
        {seconds !== undefined && ` · ${seconds.toFixed(0)} s`}
        {answer.replans > 0 && ` · ${answer.replans} replan${answer.replans > 1 ? "s" : ""}`}
      </p>
    </div>
  );
}

function TicketCard({ ticket }: { ticket: Ticket | Rejection | { error: unknown } }) {
  if ("error" in ticket) return <p className="note error">The ticket was not filed: {JSON.stringify(ticket.error)}</p>;
  if ("rejected" in ticket)
    return (
      <div className="card warn-card">
        <h3>No ticket: {ticket.request_id} was rejected</h3>
        <p>{ticket.reason}</p>
      </div>
    );
  return (
    <div className="card ticket">
      <h3>
        {ticket.id} <span className="badge ok">filed</span> <span className="how">{ticket.priority} priority</span>
      </h3>
      <p><b>{ticket.title}</b></p>
      <p className="hint">
        Filed in the mock tracker after <b>{ticket.approved_by}</b> approved exactly this payload
        ({ticket.approval_hash.slice(0, 12)}…). {ticket.affected.length} affected objects, {ticket.evidence.length} cited passages.
      </p>
    </div>
  );
}

function EvidencePanel({ answer, highlight, running }: { answer?: AgentAnswer; highlight: string | null; running: boolean }) {
  const refs = useRef<Record<string, HTMLDivElement | null>>({});
  useEffect(() => {
    if (highlight) refs.current[highlight]?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [highlight]);
  if (!answer) {
    return (
      <p className="hint">
        {running ? "The team is gathering evidence. " : ""}The evidence behind each citation in the answer appears here:
        passages with their file and lines, and the query results and graph walks the tools returned.
      </p>
    );
  }
  return (
    <>
      <div className="sources-head">
        <h2>{answer.evidence.length} cited</h2>
        <span className="pill">{answer.evidence_found} found</span>
      </div>
      <p className={`hint ${answer.citations.valid ? "" : "bad"}`}>
        {answer.citations.valid ? "Every citation resolves to evidence the tools returned." : `Unknown citations: ${answer.citations.unknown.join(", ")}`}
        {" "}Cited claims: {answer.citations.cited_claims}/{answer.citations.claims}.
      </p>
      {answer.evidence.map((e: Evidence) => {
        const fact = e.id.startsWith("sandbox:") || e.id.startsWith("graph:");
        return (
          <div key={e.handle} ref={(el) => { refs.current[e.handle] = el; }}
               className={`source used ${highlight === e.handle ? "hl" : ""}`}>
            <div className="source-top">
              <span className="handle">{e.handle}</span>
              <span className={`layer ${e.layer}`}>{e.layer}</span>
              <span className="kind">{e.kind.replace(/_/g, " ")}</span>
            </div>
            <div className="symbol" title={e.symbol}>{e.symbol}</div>
            <div className="loc" title={e.id}>
              {fact ? `${e.source} (returned by a tool during this run)` : `${e.path} · lines ${e.start_line}–${e.end_line}`}
            </div>
            <details open={highlight === e.handle}>
              <summary>{fact ? "Result" : "Excerpt"}</summary>
              <pre>{e.text}</pre>
            </details>
          </div>
        );
      })}
    </>
  );
}
