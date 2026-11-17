import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { FormsModule } from '@angular/forms';
import {
  type BusinessMetric, type DataAnswer, type QualityReport, askData, fetchMetrics, fetchQuality,
} from '../core/api';
import { Answer } from './answer';
import { Icon } from './icon';

const STATUS: Record<DataAnswer['status'], { label: string; cls: string; hint: string }> = {
  verified: { label: 'numbers traced', cls: 'ok', hint: 'The displayed numbers come from the result. Check the SQL for other business assumptions.' },
  not_verified: { label: 'not verified', cls: 'warn', hint: 'The answer has numbers the result does not hold; read the table instead.' },
  unanswerable: { label: 'not in the data', cls: 'muted', hint: 'The sample database does not record what was asked.' },
  error: { label: 'no answer', cls: 'bad', hint: 'No query the sandbox accepts could be written, or no free model answered.' },
};

/** Verified data answers: a question becomes one checked SELECT on a sample database, and every number in the
 * answer is traced to the query result by code. */
@Component({
  selector: 'eai-data-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, NgTemplateOutlet, Answer, Icon],
  templateUrl: './data-view.html',
  styleUrl: './data-view.scss',
})
export class DataView {
  readonly sandboxes = input<string[]>([]);
  readonly examples = input<string[]>([]);
  readonly showQuality = input(false);
  readonly trace = output<string>();

  protected readonly question = signal('');
  protected readonly system = signal('');
  protected readonly busy = signal(false);
  protected readonly answer = signal<DataAnswer | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly metrics = signal<BusinessMetric[]>([]);
  protected readonly metricKey = signal('');
  protected readonly start = signal('');
  protected readonly end = signal('');
  protected readonly quality = signal<QualityReport | null>(null);
  protected readonly qualityBusy = signal(false);
  protected readonly qualityError = signal('');

  protected readonly status = computed(() => {
    const a = this.answer();
    return a ? STATUS[a.status] : null;
  });
  protected readonly usableMetrics = computed(() => this.metrics().filter((m) => this.sandboxes().includes(m.system)));
  protected readonly metric = computed(() => this.metrics().find((m) => m.system + '/' + m.id === this.metricKey()));
  protected readonly qualitySystem = computed(() =>
    this.metric()?.system ?? (this.system() || (this.sandboxes().includes('commerceops') ? 'commerceops' : this.sandboxes()[0])));
  protected readonly servedBy = computed(() => [...new Set((this.answer()?.calls ?? []).map((c) => c.served_by ?? '?'))].join(', '));

  constructor() {
    fetchMetrics().then((r) => this.metrics.set(r.metrics)).catch(() => undefined);
  }

  protected async ask(q: string, selected?: BusinessMetric): Promise<void> {
    if ((!q.trim() && !selected) || this.busy()) return;
    this.question.set(q);
    this.busy.set(true);
    this.error.set(null);
    this.answer.set(null);
    try {
      this.answer.set(await askData(selected?.title ?? q.trim(), selected?.system ?? (this.system() || undefined),
        selected?.id, selected ? this.start() : undefined, selected ? this.end() : undefined));
    } catch (err) {
      this.error.set(String(err).replace(/^Error: /, ''));
    } finally {
      this.busy.set(false);
    }
  }

  protected runMetric(): void {
    const m = this.metric();
    if (m) void this.ask(m.title, m);
  }

  protected async checkQuality(): Promise<void> {
    const system = this.qualitySystem();
    if (!system || this.qualityBusy()) return;
    this.quality.set(null);
    this.qualityError.set('');
    this.qualityBusy.set(true);
    try {
      this.quality.set(await fetchQuality(system));
    } catch (err) {
      this.qualityError.set(String(err).replace(/^Error: /, ''));
    } finally {
      this.qualityBusy.set(false);
    }
  }

  protected scrollToResult(): void {
    document.getElementById('data-result')?.scrollIntoView({ behavior: 'smooth' });
  }

  protected cell(v: unknown): string {
    return v === null || v === undefined ? '—' : String(v);
  }

  protected short(id: string): string {
    return id.split(':').slice(2).join(':') || id;
  }

  protected when(at: string): string {
    return new Date(at).toLocaleString();
  }
}
