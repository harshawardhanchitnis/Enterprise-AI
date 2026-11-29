import { Injectable, computed, signal } from '@angular/core';
import {
  type AgentAnswer, type Contradiction, type Finding, type PlanStep, type Rejection, type Ticket, type ToolEvent,
  fetchAgentState, resumeAgent, streamAgent,
} from './api';

export const ROLE: Record<string, string | undefined> = {
  code_analyst: 'Code Analyst',
  data_analyst: 'Data & BI Analyst',
  impact_analyst: 'Impact Analyst',
};
const SAVED_THREAD = 'eai.agent.thread';

export interface ToolRow extends Partial<ToolEvent> { tool: string; args: Record<string, unknown>; pending?: boolean }
export interface StepView extends PlanStep { running?: boolean; tools: ToolRow[]; finding?: Finding }
export interface Replan { reason: string[]; added: PlanStep[]; dropped: string[]; how: string }
export interface Verification { passed: boolean; problems: string[]; checked_by: string[]; revise: boolean; pruned?: number }
export interface Run {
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

export const newRun = (question: string): Run => ({
  question, steps: [], contradictions: [], replans: [], verifications: [], phase: 'Planning…', running: true,
  startedAt: Date.now(), approvalVersion: 0,
});

function updateStep(run: Run, id: string, patch: (s: StepView) => Partial<StepView>): StepView[] {
  return run.steps.map((s) => (s.id === id ? { ...s, ...patch(s) } : s));
}

/** One streamed event applied to the run, mirroring what the server's graph did. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function apply(run: Run, event: string, d: any): Run {
  const done = () => (Date.now() - run.startedAt) / 1000;
  switch (event) {
    case 'start':
      return { ...run, threadId: d.thread_id, phase: d.resumed ? `Resuming at ${d.next.join(', ')}…` : 'Planning…' };
    case 'plan':
      return { ...run, steps: d.steps.map((s: PlanStep) => ({ ...s, tools: [] })), planSource: d.source, rationale: d.rationale, phase: 'Plan ready' };
    case 'step':
      return { ...run, steps: updateStep(run, d.step, () => ({ running: true })), phase: `${ROLE[d.agent] ?? d.agent} is working on ${d.step}…` };
    case 'tool_call':
      return { ...run, steps: updateStep(run, d.step, (s) => ({ tools: [...s.tools, { tool: d.tool, args: d.args, pending: true }] })) };
    case 'tool_result':
      return { ...run, steps: updateStep(run, d.step, (s) => {
        const tools = [...s.tools];
        const i = tools.map((t) => t.pending && t.tool === d.tool).lastIndexOf(true);
        if (i >= 0) tools[i] = { ...d, pending: false };
        else tools.push({ ...d, pending: false });
        return { tools };
      }) };
    case 'finding':
      return { ...run, steps: updateStep(run, d.step, () => ({ finding: d, running: false, status: 'done' })) };
    case 'contradiction':
      return { ...run, contradictions: [...run.contradictions, d], phase: 'The graph and the database disagree' };
    case 'replan': {
      const dropped = new Set<string>(d.dropped);
      const finished = run.steps.filter((s) => s.status !== 'pending');
      const added = d.added.map((s: PlanStep) => ({ ...s, tools: [] }));
      const rest = run.steps.filter((s) => s.status === 'pending' && !dropped.has(s.id));
      const gone = run.steps.filter((s) => dropped.has(s.id)).map((s) => ({ ...s, status: 'dropped' as const }));
      return { ...run, steps: [...finished.filter((s) => !dropped.has(s.id)), ...added, ...rest, ...gone], replans: [...run.replans, d], phase: 'Replanned' };
    }
    case 'node_done': {
      const pending = run.steps.some((s) => s.status === 'pending');
      if ((d.node === 'check' || d.node === 'replan') && !pending) return { ...run, phase: 'Writing the answer…' };
      if (d.node === 'synthesize') return { ...run, phase: 'Verifying…' };
      return run;
    }
    case 'draft':
      return { ...run, phase: d.revision ? 'Revising the answer…' : 'Verifying…' };
    case 'verify':
      return { ...run, verifications: [...run.verifications, d],
               phase: d.passed ? (d.pruned ? `Verified after removing ${d.pruned} unconfirmed statement${d.pruned > 1 ? 's' : ''}` : 'Verified')
                 : d.revise ? 'Sent back for revision…' : 'Not verified' };
    case 'approval':
      return { ...run, approvalId: d.id, approvalVersion: run.approvalVersion + 1, phase: 'Ticket proposed: waiting for a person' };
    case 'approval_required':
      return { ...run, approvalId: d.request_id, paused: true, approvalVersion: run.approvalVersion + 1,
               phase: 'Paused: a person must approve, edit or reject the ticket' };
    case 'approval_waiting':
      return { ...run, approvalVersion: run.approvalVersion + 1, phase: 'Still waiting: the ticket is not approved' };
    case 'approval_refused':
      return { ...run, approvalVersion: run.approvalVersion + 1, phase: `Approval refused: ${d.message ?? d.code}` };
    case 'ticket':
      return { ...run, ticket: d, paused: false, approvalVersion: run.approvalVersion + 1 };
    case 'answer':
      return { ...run, answer: d, ticket: d.ticket ?? run.ticket };
    case 'guard':
      return d.blocked ? { ...run, phase: 'Refused by the input guard' } : run;
    case 'done':
      if (d.blocked) return { ...run, running: false, error: d.message, phase: 'Refused by the input guard', next: [], seconds: done() };
      if (d.waiting_for_approval) {
        return { ...run, running: false, paused: true, next: d.next ?? ['await_approval'],
                 phase: 'Paused: a person must approve, edit or reject the ticket', seconds: done() };
      }
      return { ...run, running: false, answer: run.answer ?? d.answer ?? undefined, next: [], paused: false,
               phase: d.already_finished ? 'Already finished' : run.answer?.verified === false ? 'Finished, not verified' : 'Finished',
               seconds: done() };
    case 'error':
      return { ...run, running: false, error: d.message, phase: 'Stopped by an error' };
    default:
      return run;
  }
}

/** A saved run (from its checkpoints) as the page shows it. */
export async function loadRun(threadId: string): Promise<Run> {
  const s = await fetchAgentState(threadId);
  const steps: StepView[] = (s.plan ?? []).map((p) => ({
    ...p, tools: s.tool_events.filter((e) => e.step === p.id), finding: s.findings.find((f) => f.step === p.id),
  }));
  const next = s.next ?? [];
  // replans are in the trace: "r1.1 impact_analyst: goal" per added step
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const replans: Replan[] = (s.trace ?? []).filter((t) => t['node'] === 'replan').map((t: any) => ({
    reason: t.because ?? [], dropped: t.dropped ?? [], how: t.how ?? '',
    added: (t.added ?? []).map((line: string) => {
      const [head, ...goal] = line.split(': ');
      const [id, agent] = head.split(' ');
      return { id, agent, goal: goal.join(': '), status: 'pending' } as PlanStep;
    }),
  }));
  return {
    threadId, question: s.question, steps, planSource: s.plan_source, contradictions: s.contradictions ?? [],
    replans, verifications: [], answer: s.answer ?? undefined, ticket: s.ticket, running: false, next,
    approvalId: s.approval?.request_id, approvalVersion: 0, paused: next.includes('await_approval'),
    phase: next.includes('await_approval') ? 'Paused: a person must approve, edit or reject the ticket'
      : next.length ? `Stopped before ${next.join(', ')}: resume to continue`
        : s.answer && !s.answer.verified ? 'Finished, not verified' : 'Finished',
    startedAt: Date.now(),
  };
}

/** The agent team's current run. A service, so a running team keeps going while another page is open. */
@Injectable({ providedIn: 'root' })
export class AgentRunService {
  readonly run = signal<Run | null>(null);
  readonly highlight = signal<string | null>(null);
  readonly canResume = computed(() => {
    const r = this.run();
    return !!r && !r.running && !!r.threadId && (r.next?.length ?? 0) > 0;
  });
  private abort: AbortController | null = null;
  private restored = false;

  /** Show the last run of this browser once (it is kept on the server by its thread ID). */
  restore(): void {
    if (this.restored) return;
    this.restored = true;
    let saved: string | null = null;
    try {
      saved = localStorage.getItem(SAVED_THREAD);
    } catch {
      saved = null;
    }
    if (saved && !this.run()) loadRun(saved).then((r) => this.run.set(r)).catch(() => undefined);
  }

  /** Sign-out: stop following any run and forget this browser's last one, so the next person starts clean. */
  forget(): void {
    this.abort?.abort();
    this.run.set(null);
    this.highlight.set(null);
    this.restored = false;
    try {
      localStorage.removeItem(SAVED_THREAD);
    } catch {
      /* private mode */
    }
  }

  /** Open a saved run by its thread ID: an approver's inbox, or a link to /agents?thread=... */
  async open(threadId: string): Promise<void> {
    this.restored = true;
    if (this.run()?.running) return;
    this.highlight.set(null);
    this.run.set(await loadRun(threadId));
    try {
      localStorage.setItem(SAVED_THREAD, threadId);
    } catch {
      /* private mode: the run is still on the server */
    }
  }

  ask(question: string, systems: string[] | undefined, allowActions: boolean): void {
    const q = question.trim();
    if (!q || this.run()?.running) return;
    this.highlight.set(null);
    this.run.set(newRun(q));
    void this.follow((onEvent, signal) => streamAgent({ question: q, systems, allow_actions: allowActions }, onEvent, signal));
  }

  stop(): void {
    this.abort?.abort();
    const id = this.run()?.threadId;
    this.run.update((r) => (r ? { ...r, running: false, phase: 'Stopping…' } : r));
    // The server cancels the run and keeps every finished node; read back where it stopped.
    if (id) setTimeout(() => loadRun(id).then((r) => this.run.set(r)).catch(() => undefined), 800);
  }

  resume(): void {
    const r = this.run();
    if (!r?.threadId || r.running) return;
    const id = r.threadId;
    this.run.set({ ...r, running: true, error: undefined, phase: 'Resuming…', startedAt: Date.now() });
    void this.follow((onEvent, signal) => resumeAgent(id, onEvent, signal));
  }

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  private async follow(start: (onEvent: (e: string, d: any) => void, signal: AbortSignal) => Promise<void>): Promise<void> {
    const controller = new AbortController();
    this.abort = controller;
    try {
      await start((event, data) => {
        this.run.update((prev) => (prev ? apply(prev, event, data) : prev));
        if (event === 'start' && data.thread_id) {
          try {
            localStorage.setItem(SAVED_THREAD, data.thread_id);
          } catch {
            /* private mode: the run is still on the server */
          }
        }
      }, controller.signal);
      this.run.update((prev) => (prev && prev.running ? { ...prev, running: false } : prev));
    } catch (err) {
      if ((err as Error).name !== 'AbortError') this.run.update((prev) => (prev ? { ...prev, running: false, error: String(err) } : prev));
    }
  }
}
