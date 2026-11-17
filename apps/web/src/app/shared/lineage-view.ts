import { ChangeDetectionStrategy, Component, computed, effect, input, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import {
  type EstateMap, type MapEdge, type MapNode, type Neighbourhood, fetchEstateMap, fetchPassage, fetchTrace,
} from '../core/api';
import { Icon } from './icon';
import { Lanes } from './lanes';

type Direction = 'upstream' | 'downstream';
type Passage = Awaited<ReturnType<typeof fetchPassage>>;

function exportDiagram(nodes: MapNode[], edges: MapEdge[], format: 'mmd' | 'json'): void {
  const ids = new Map(nodes.map((n, index) => [n.id, 'n' + index]));
  const label = (s: string) => s.replace(/[^a-zA-Z0-9 _./:()-]/g, ' ').trim();
  const lines = ['flowchart LR', ...nodes.map((n) => '  ' + ids.get(n.id) + '["' + label(n.name) + '"]')];
  for (const { src, dst, type, confidence } of edges) {
    if (ids.has(src) && ids.has(dst)) {
      lines.push('  ' + ids.get(src) + (confidence === 'possible' ? ' -.-> ' : ' --> ') + '|' + label(type) + '| ' + ids.get(dst));
    }
  }
  const data = format === 'mmd' ? lines.join('\n') : JSON.stringify({ nodes, edges }, null, 2);
  const url = URL.createObjectURL(new Blob([data], { type: 'text/plain;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'estate-lineage.' + format;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Estate lineage: an overview grouped by system or Power BI workspace, or a focused trace of one asset. */
@Component({
  selector: 'eai-lineage-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, Icon, Lanes],
  templateUrl: './lineage-view.html',
  styleUrl: './lineage-view.scss',
})
export class LineageView {
  readonly systems = input<string[]>([]);
  readonly initialId = input('');
  readonly initialSystem = input('');
  readonly fixedSystem = input(false);
  readonly compact = input(false);

  protected readonly target = signal('');
  protected readonly direction = signal<Direction>('upstream');
  protected readonly system = signal('');
  protected readonly kind = signal('');
  protected readonly groupBy = signal<'system' | 'workspace'>('system');
  protected readonly workspace = signal('');
  protected readonly nameFilter = signal('');
  protected readonly map = signal<Neighbourhood | EstateMap | null>(null);
  protected readonly groupKinds = signal<string[]>([]);
  protected readonly selected = signal<MapNode | null>(null);
  protected readonly error = signal('');
  protected readonly busy = signal(false);
  protected readonly evidence = signal<Passage | null>(null);
  protected readonly evidenceError = signal('');
  protected readonly noEffects = new Map();
  private request = 0;

  protected readonly overview = computed(() => {
    const m = this.map();
    return m && 'groups' in m ? (m as EstateMap) : null;
  });
  protected readonly groups = computed(() => {
    const o = this.overview();
    if (!o) return [];
    return Object.entries(o.group_nodes).map(([key, ids]) => {
      const included = new Set(ids);
      return { key, label: o.group_labels[key], count: ids.length,
        nodes: o.nodes.filter((n) => included.has(n.id)),
        edges: o.edges.filter((e) => included.has(e.src) && included.has(e.dst)) };
    });
  });
  protected readonly matching = computed(() => {
    const f = this.nameFilter().toLowerCase();
    return (this.map()?.nodes ?? []).filter((n) => !f || n.name.toLowerCase().includes(f));
  });
  protected readonly evidenceId = computed(() => {
    const s = this.selected();
    if (!s) return null;
    return s.evidence_id ?? s.passage_id ?? this.map()?.edges.find((e) => (e.src === s.id || e.dst === s.id) && e.evidence)?.evidence ?? null;
  });

  constructor() {
    effect(() => {
      const id = this.initialId();
      untracked(() => this.target.set(id));
    });
    effect(() => {
      const systems = this.systems();
      const initial = this.initialSystem();
      untracked(() => {
        if (initial) this.system.set(initial);
        else if (!this.system() && systems.includes('commerceops')) this.system.set('commerceops');
      });
    });
    effect(() => {
      const target = this.target();
      const direction = this.direction();
      const system = this.system();
      const kind = this.kind();
      const groupBy = this.groupBy();
      const workspace = this.workspace();
      untracked(() => this.load(target, direction, system, kind, groupBy, workspace));
    });
    effect(() => {
      const id = this.evidenceId();
      untracked(() => {
        this.evidence.set(null);
        this.evidenceError.set('');
      });
      if (id) fetchPassage(id).then((p) => this.evidence.set(p)).catch((e: unknown) => this.evidenceError.set(String(e)));
    });
  }

  private load(target: string, direction: Direction, system: string, kind: string, groupBy: string, workspace: string): void {
    const ticket = ++this.request;
    this.map.set(null);
    this.busy.set(true);
    this.selected.set(null);
    this.error.set('');
    const request = target ? fetchTrace(target, direction, this.fixedSystem() ? system : '') :
      fetchEstateMap(system, kind, groupBy, workspace);
    request
      .then((value) => {
        if (ticket !== this.request) return;
        this.map.set(value);
        if ('groups' in value) {
          const groups = (value as EstateMap).groups;
          this.groupKinds.set([...new Set(Object.values(groups).flatMap((g) => Object.keys(g)))].sort());
        }
      })
      .catch((err: unknown) => { if (ticket === this.request) this.error.set(String(err)); })
      .finally(() => { if (ticket === this.request) this.busy.set(false); });
  }

  protected chooseSystem(value: string): void {
    this.system.set(value);
    this.kind.set('');
    this.groupKinds.set([]);
    this.workspace.set('');
  }

  protected trace(id: string): void {
    this.target.set(id);
    this.nameFilter.set('');
  }

  protected download(format: 'mmd' | 'json'): void {
    const m = this.map();
    if (m) exportDiagram(m.nodes, m.edges, format);
  }

  protected kindLabel(kind: string): string {
    return kind.replaceAll('_', ' ');
  }
}
