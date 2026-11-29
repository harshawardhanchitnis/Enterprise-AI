import {
  ChangeDetectionStrategy, Component, ElementRef, OnDestroy, afterRenderEffect, computed, effect, inject, signal, viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { type Evidence, type Rejection, type Ticket } from '../../core/api';
import { AgentRunService, ROLE, type Replan } from '../../core/agent-run.service';
import { SessionService } from '../../core/session.service';
import { Answer } from '../../shared/answer';
import { problemView } from '../../shared/problems';
import { Icon, Mark } from '../../shared/icon';
import { SourceCard } from '../../shared/source-card';
import { ApprovalCard } from './approval-card';
import { ApprovalInbox } from './approval-inbox';

const KIND: Record<string, string | undefined> = {
  missing_in_db: 'In the graph, not in the database',
  missing_in_graph: 'In the database, not in the graph',
  not_in_sandbox: 'The database does not hold this system',
};
const EXAMPLES = [
  'If I rename owners.telephone, what breaks across SQL, code and Power BI, and how many owners have a telephone on file?',
  'How many visits are there per month in the sample data, and which Power BI visuals show visits per month?',
  'Where is the owner search by last name implemented, and which repository method does it call?',
  'Query the sample database for how many rows Sales.Customers has, and list the stored procedures that read that table.',
];

@Component({
  selector: 'eai-agents',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, Answer, ApprovalCard, ApprovalInbox, Icon, Mark, SourceCard],
  templateUrl: './agents.html',
  styleUrl: './agents.scss',
})
export class Agents implements OnDestroy {
  protected readonly team = inject(AgentRunService);
  protected readonly session = inject(SessionService);
  protected readonly role = ROLE;
  protected readonly kinds = KIND;
  protected readonly examples = EXAMPLES;
  protected readonly input = signal('');
  protected readonly system = signal('');
  protected readonly allowActions = signal(false);
  private readonly now = signal(Date.now());
  private readonly timer = setInterval(() => this.now.set(Date.now()), 1000);
  private readonly end = viewChild<ElementRef<HTMLElement>>('end');
  private readonly evidencePanel = viewChild<ElementRef<HTMLElement>>('evidence');

  protected readonly run = this.team.run;
  protected readonly mayRequest = computed(() => {
    const auth = this.session.auth();
    return !auth?.required || this.session.hasRole('developer', 'data');
  });
  protected readonly elapsed = computed(() => {
    const r = this.run();
    if (!r) return undefined;
    return r.running ? (this.now() - r.startedAt) / 1000 : r.seconds;
  });
  protected readonly failedChecks = computed(() => (this.run()?.verifications ?? []).filter((v) => !v.passed));
  /** Read the approval inbox again whenever the run on screen, or its approval, changes. */
  protected readonly inboxKey = computed(() => {
    const r = this.run();
    return r ? `${r.threadId ?? ''}:${r.approvalVersion}:${r.running}:${r.paused}` : '';
  });
  protected readonly openError = signal<string | null>(null);

  constructor() {
    const thread = inject(ActivatedRoute).snapshot.queryParamMap.get('thread');
    if (thread) void this.openRun(thread);
    else this.team.restore();
    afterRenderEffect(() => {
      const r = this.run();
      void r?.steps.length; void r?.answer; void r?.contradictions.length;
      // Follow a run as it grows; with no run, stay at the top, where the approval inbox is.
      if (!r) return;
      this.end()?.nativeElement.scrollIntoView({ behavior: 'smooth', block: 'end' });
    });
    effect(() => {
      const h = this.team.highlight();
      if (!h) return;
      queueMicrotask(() => this.evidencePanel()?.nativeElement.querySelector(`[data-handle="${h}"]`)
        ?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }));
    });
  }

  ngOnDestroy(): void {
    clearInterval(this.timer);
  }

  protected async openRun(threadId: string): Promise<void> {
    this.openError.set(null);
    try {
      await this.team.open(threadId);
    } catch (err) {
      this.openError.set(`Could not open run ${threadId}: ${(err as Error).message ?? err}`);
    }
  }

  protected ask(text = this.input()): void {
    if (!text.trim() || this.run()?.running) return;
    this.input.set('');
    this.team.ask(text, this.system() ? [this.system()] : undefined, this.allowActions() && this.mayRequest());
  }

  protected key(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      this.ask();
    }
  }

  protected argText(args: Record<string, unknown>): string {
    const main = args['query'] ?? args['sql'] ?? args['id'] ?? args['name'] ?? '';
    return typeof main === 'string' ? main : JSON.stringify(args);
  }

  protected json(v: unknown): string {
    return JSON.stringify(v);
  }

  protected isFact(e: Evidence): boolean {
    return e.id.startsWith('sandbox:') || e.id.startsWith('graph:');
  }

  protected kindLabel(kind: string): string {
    return kind.replace(/_/g, ' ');
  }

  protected readonly problem = problemView;

  protected checkMark(status: string): string {
    return status === 'passed' ? '✓' : status === 'failed' ? '✗' : '–';
  }

  protected asTicket(t: unknown): Ticket | null {
    return t && typeof t === 'object' && 'id' in t && !('rejected' in t) && !('error' in t) ? (t as Ticket) : null;
  }

  protected asRejection(t: unknown): Rejection | null {
    return t && typeof t === 'object' && 'rejected' in t ? (t as Rejection) : null;
  }

  protected ticketError(t: unknown): string | null {
    return t && typeof t === 'object' && 'error' in t ? JSON.stringify((t as { error: unknown }).error) : null;
  }

  protected replanText(rp: Replan): string {
    const added = rp.added.length
      ? 'Added ' + rp.added.map((s) => `${s.id} (${ROLE[s.agent] ?? s.agent})`).join(', ')
      : 'No step added';
    return `${added}${rp.dropped.length ? '; dropped ' + rp.dropped.join(', ') : ''}.`;
  }

  protected costText(): string {
    const llm = this.run()?.answer?.llm;
    if (!llm) return '';
    return llm.calls_with_reported_cost ? `reported cost ${llm.reported_cost_total ?? 0}` : 'no cost information';
  }
}
