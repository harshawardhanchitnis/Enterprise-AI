import { ChangeDetectionStrategy, Component, computed, effect, input, output, signal } from '@angular/core';
import { type ActionRequest, type User, fetchApprovals } from '../../core/api';
import { Icon } from '../../shared/icon';

/** Change requests waiting for a person. Approvers see every pending request, so one can review a run that was
 * started in someone else's browser; anyone else sees the requests their own runs made. */
@Component({
  selector: 'eai-approval-inbox',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon],
  template: `
    @if (shown().length) {
      <section class="card inbox" aria-label="Change requests waiting for approval">
        <div class="card-head">
          <h3><eai-icon name="shield" [size]="16" /> Waiting for approval <span class="pill gold">{{ shown().length }}</span></h3>
          <span class="spacer"></span>
          <button type="button" class="btn ghost sm" (click)="load()">Refresh</button>
        </div>
        <ul>
          @for (r of shown(); track r.id) {
            <li>
              <div class="what">
                <b>{{ r.payload.title }}</b>
                <span class="hint">{{ r.id }} · {{ whose(r) }} · {{ when(r.created_at) }}</span>
              </div>
              <button type="button" class="btn sm" [class.gold]="mayApprove(r)" (click)="openRun.emit(r.thread_id)">
                {{ mayApprove(r) ? 'Review' : 'Open' }}</button>
            </li>
          }
        </ul>
      </section>
    }
    @if (error()) { <p class="note error">Could not load the requests waiting for approval: {{ error() }}</p> }
  `,
  styles: [`
    .inbox ul { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
    .inbox li { display: flex; align-items: center; gap: 12px; padding: 9px 12px; border-radius: 10px;
      background: var(--canvas); border: 1px solid var(--line); }
    .what { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
    .what b { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--navy-900); }
  `],
})
export class ApprovalInbox {
  readonly user = input<User | null>(null);
  /** Changes whenever the open run changes, so the list is read again. */
  readonly refresh = input('');
  /** The request of the run on screen: its card is already shown, so it is left out here. */
  readonly current = input<string | undefined>(undefined);
  readonly openRun = output<string>();

  protected readonly requests = signal<ActionRequest[]>([]);
  protected readonly error = signal<string | null>(null);
  protected readonly shown = computed(() => this.requests().filter((r) => r.id !== this.current()));

  constructor() {
    effect(() => {
      void this.refresh();
      void this.load();
    });
  }

  async load(): Promise<void> {
    try {
      this.requests.set((await fetchApprovals('pending')).requests);
      this.error.set(null);
    } catch (err) {
      this.error.set((err as Error).message ?? String(err));
    }
  }

  protected own(r: ActionRequest): boolean {
    return !!this.user() && r.requested_by === this.user()!.username;
  }

  protected mayApprove(r: ActionRequest): boolean {
    const u = this.user();
    return !u || (u.roles.includes('approver') && !this.own(r));
  }

  protected whose(r: ActionRequest): string {
    return this.own(r) ? 'requested by your run' : `requested by ${r.requested_by ?? 'a run with logins off'}`;
  }

  protected when(iso: string): string {
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  }
}
