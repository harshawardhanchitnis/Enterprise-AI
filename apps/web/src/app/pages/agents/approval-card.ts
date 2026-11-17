import { ChangeDetectionStrategy, Component, computed, effect, input, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import {
  type ActionRequest, type TicketPayload, type User, approveRequest, editRequest, fetchApproval, rejectRequest,
} from '../../core/api';
import { Icon } from '../../shared/icon';

const APPROVER = 'eai.approver.name';
const EVENT_TEXT: Record<string, string | undefined> = {
  proposed: 'proposed',
  approved: 'approved',
  edited: 'edited the ticket',
  approval_voided: 'approval voided: the ticket changed after it was approved',
  rejected: 'rejected',
  applied: 'filed the ticket',
  approval_refused: 'approval refused when filing',
  write_refused: 'the tracker refused the write',
};

function savedName(): string {
  try {
    return localStorage.getItem(APPROVER) ?? '';
  } catch {
    return '';
  }
}

/** The approval gate: what the Action agent wants to write, waiting for a person. Approving binds the approval
 * to the payload's hash; any edit changes the hash and voids it; the run continues only when the request is
 * approved (the ticket is filed) or rejected (nothing is written). */
@Component({
  selector: 'eai-approval-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, Icon],
  templateUrl: './approval-card.html',
  styleUrl: './approval-card.scss',
})
export class ApprovalCard {
  readonly user = input<User | null>(null);
  readonly requestId = input.required<string>();
  readonly version = input(0);
  readonly canContinue = input(false);
  readonly continueRun = output<void>();

  protected readonly req = signal<ActionRequest | null>(null);
  protected readonly by = signal(savedName());
  protected readonly editing = signal(false);
  protected readonly draft = signal<TicketPayload | null>(null);
  protected readonly reason = signal('');
  protected readonly error = signal<string | null>(null);
  protected readonly busy = signal(false);

  protected readonly who = computed(() => this.user()?.username ?? (this.by().trim() || 'local approver'));
  protected readonly approver = computed(() => !this.user() || this.user()!.roles.includes('approver'));
  protected readonly ownRun = computed(() => !!this.user() && this.req()?.requested_by === this.user()!.username);
  protected readonly mayApprove = computed(() => this.approver() && !this.ownRun());
  protected readonly mayEdit = computed(() => this.approver() || this.ownRun());
  protected readonly open = computed(() => ['pending', 'approved'].includes(this.req()?.status ?? ''));
  protected readonly payload = computed(() => (this.editing() && this.draft()) || this.req()?.payload);
  protected readonly voided = computed(() => (this.req()?.history ?? []).some((h) => h.event === 'approval_voided'));
  protected readonly eventText = EVENT_TEXT;

  constructor() {
    effect(() => {
      const id = this.requestId();
      this.version();
      fetchApproval(id).then((r) => this.req.set(r)).catch((e: Error) => this.error.set(String(e.message ?? e)));
    });
  }

  private async act(fn: () => Promise<ActionRequest>): Promise<void> {
    this.busy.set(true);
    this.error.set(null);
    try {
      try {
        localStorage.setItem(APPROVER, this.by());
      } catch {
        /* private mode */
      }
      this.req.set(await fn());
      this.editing.set(false);
    } catch (e) {
      this.error.set(String((e as Error).message ?? e));
    } finally {
      this.busy.set(false);
    }
  }

  protected approve(): void {
    const r = this.req();
    if (r) void this.act(() => approveRequest(r.id, this.who()));
  }

  protected startEdit(): void {
    const r = this.req();
    if (!r) return;
    this.draft.set({ ...r.payload });
    this.editing.set(true);
  }

  protected saveEdit(): void {
    const r = this.req();
    const d = this.draft();
    if (r && d) void this.act(() => editRequest(r.id, d, this.who()));
  }

  protected reject(): void {
    const r = this.req();
    if (r) void this.act(() => rejectRequest(r.id, this.reason().trim(), this.who()));
  }

  protected patchDraft(patch: Partial<TicketPayload>): void {
    this.draft.update((d) => (d ? { ...d, ...patch } : d));
  }

  protected when(at: string): string {
    return at.replace('T', ' ').replace('+00:00', ' UTC');
  }

  protected hashChange(h: Record<string, unknown>): string {
    return typeof h['new_hash'] === 'string' ? `(payload ${String(h['old_hash']).slice(0, 8)}… → ${String(h['new_hash']).slice(0, 8)}…)` : '';
  }

  protected reasonOf(h: Record<string, unknown>): string {
    return typeof h['reason'] === 'string' && h['event'] !== 'approval_voided' ? `: ${h['reason']}` : '';
  }
}
