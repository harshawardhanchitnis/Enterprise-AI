import { DecimalPipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { type Freshness, fetchFreshness } from '../../core/api';
import { SessionService } from '../../core/session.service';
import { Icon } from '../../shared/icon';
import { LANE_TITLES } from '../../shared/lanes';

interface Start { path: string; icon: string; title: string; text: string }

const STARTS: Start[] = [
  { path: '/', icon: 'ask', title: 'Ask a question', text: 'A cited answer from the code, SQL, ETL packages and reports.' },
  { path: '/agents', icon: 'agents', title: 'Ask the agent team', text: 'Plans, tool calls, graph-versus-database checks and a verifier.' },
  { path: '/map', icon: 'map', title: 'See what a change breaks', text: 'Walk the dependency graph from any column, class or measure.' },
  { path: '/data', icon: 'data', title: 'Get a verified number', text: 'One checked read-only query; every number traced to its result.' },
];

@Component({
  selector: 'eai-overview',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DecimalPipe, RouterLink, Icon],
  templateUrl: './overview.html',
  styleUrl: './overview.scss',
})
export class Overview {
  protected readonly session = inject(SessionService);
  protected readonly starts = STARTS;

  protected readonly layers = computed(() => {
    const by = this.session.status()?.index.by_layer ?? {};
    const total = Object.values(by).reduce((a, b) => a + b, 0) || 1;
    return Object.entries(by).sort((a, b) => b[1] - a[1])
      .map(([layer, n]) => ({ layer, title: LANE_TITLES[layer] ?? layer, n, pct: (100 * n) / total }));
  });

  protected readonly systems = computed(() =>
    Object.entries(this.session.status()?.systems ?? {}).sort((a, b) => a[0].localeCompare(b[0]))
      .map(([system, sources]) => ({ system, sources, sandbox: this.session.sandboxes().includes(system) })));

  protected readonly builtAt = computed(() => {
    const at = this.session.status()?.index.built_at;
    return at ? new Date(at).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : null;
  });

  /** Which systems' sources changed since the index was built (null until known; a failed check shows nothing). */
  protected readonly freshness = signal<Freshness | null>(null);

  constructor() {
    fetchFreshness().then((f) => this.freshness.set(f)).catch(() => this.freshness.set(null));
  }

  protected changes(s: Freshness['systems'][number]): string {
    const parts = [[s.changed, 'changed'], [s.added, 'added'], [s.removed, 'removed']]
      .filter(([n]) => (n as number) > 0).map(([n, w]) => `${n} ${w}`);
    return `${parts.join(', ')} file${s.changed + s.added + s.removed === 1 ? '' : 's'}`;
  }
}
