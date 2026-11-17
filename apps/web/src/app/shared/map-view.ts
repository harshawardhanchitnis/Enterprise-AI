import { ChangeDetectionStrategy, Component, computed, effect, input, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import {
  type GraphNodeRef, type ImpactItem, type Layer, type MapEdge, type MapNode,
  fetchDependencies, fetchImpactWith, fetchNeighbourhood, searchNodes,
} from '../core/api';
import { Icon } from './icon';
import { LANES, Lanes } from './lanes';

export type MapMode = 'neighbours' | 'impact' | 'dependencies';
export interface MapPreset { query: string; mode?: MapMode; layers?: Layer[] }
const MAX_DRAWN = 60;

/** The impact explorer: one graph across code, data, ETL and Power BI, from any object outwards. */
@Component({
  selector: 'eai-map-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, Icon, Lanes],
  templateUrl: './map-view.html',
  styleUrl: './map-view.scss',
})
export class MapView {
  readonly preset = input<MapPreset | null>(null);
  readonly compact = input(false);

  protected readonly lanes = LANES;
  protected readonly query = signal('owners.telephone');
  protected readonly matches = signal<GraphNodeRef[]>([]);
  protected readonly target = signal<{ id: string; name: string; kind: string; layer: Layer } | null>(null);
  protected readonly mode = signal<MapMode>('impact');
  protected readonly layers = signal<Layer[]>(LANES);
  protected readonly lineage = signal(false);
  protected readonly depth = signal(1);
  protected readonly nodes = signal<MapNode[]>([]);
  protected readonly edges = signal<MapEdge[]>([]);
  protected readonly items = signal<ImpactItem[] | null>(null);
  protected readonly selected = signal<MapNode | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly truncated = signal(false);
  protected readonly busy = signal(false);
  protected readonly effects = computed(() => new Map((this.items() ?? []).map((i) => [i.id, i])));
  private request = 0;

  constructor() {
    effect(() => {
      const p = this.preset();
      untracked(() => {
        if (p) {
          this.query.set(p.query);
          if (p.mode) this.mode.set(p.mode);
          if (p.layers) this.layers.set(p.layers);
        }
        void this.find();
      });
    });
    effect(() => {
      const target = this.target();
      const mode = this.mode();
      const layers = this.layers();
      const lineage = this.lineage();
      const depth = this.depth();
      if (target) untracked(() => void this.load(target, mode, layers, lineage, depth));
    });
  }

  protected async find(): Promise<void> {
    this.error.set(null);
    try {
      const res = await searchNodes(this.query());
      this.matches.set(res.nodes);
      if (res.nodes.length) this.target.set(res.nodes[0]);
      else this.error.set(`No graph object matches “${this.query()}”.`);
    } catch (err) {
      this.error.set(String(err));
    }
  }

  private async load(target: { id: string; name: string; kind: string; layer: Layer }, mode: MapMode, layers: Layer[],
                     lineage: boolean, depth: number): Promise<void> {
    const ticket = ++this.request;
    this.busy.set(true);
    try {
      if (mode === 'neighbours') {
        const res = await fetchNeighbourhood(target.id, depth, layers);
        if (ticket !== this.request) return;
        this.nodes.set(res.nodes);
        this.edges.set(res.edges);
        this.items.set(null);
        this.truncated.set(res.truncated);
      } else {
        const list = mode === 'impact' ? (await fetchImpactWith(target.id, lineage)).impacted : (await fetchDependencies(target.id)).dependencies;
        if (ticket !== this.request) return;
        const kept = list.filter((it) => layers.includes(it.layer));
        const drawn = kept.slice(0, MAX_DRAWN);
        const ids = new Set([target.id, ...drawn.map((d) => d.id)]);
        const center: MapNode = { id: target.id, kind: target.kind, layer: target.layer, name: target.name, path: null, source: null };
        this.nodes.set([center, ...drawn.map((d) => ({ id: d.id, kind: d.kind, layer: d.layer, name: d.name, path: d.path, source: null }))]);
        const seen = new Set<string>();
        const es: MapEdge[] = [];
        for (const it of drawn) {
          for (const v of it.via) {
            const key = `${v.src}|${v.dst}|${v.type}`;
            if (ids.has(v.src) && ids.has(v.dst) && !seen.has(key)) {
              seen.add(key);
              es.push({ src: v.src, dst: v.dst, type: v.type, confidence: v.confidence });
            }
          }
        }
        this.edges.set(es);
        this.items.set(kept);
        this.truncated.set(kept.length > MAX_DRAWN);
      }
      this.selected.set(null);
      this.error.set(null);
    } catch (err) {
      if (ticket === this.request) this.error.set(String(err));
    } finally {
      if (ticket === this.request) this.busy.set(false);
    }
  }

  protected toggle(layer: Layer): void {
    this.layers.update((ls) => (ls.includes(layer) ? ls.filter((x) => x !== layer) : [...ls, layer]));
  }

  protected explore(node: MapNode, mode: MapMode): void {
    this.target.set({ id: node.id, name: node.name, kind: node.kind, layer: node.layer });
    this.mode.set(mode);
  }

  protected pickItem(it: ImpactItem): void {
    this.selected.set({ id: it.id, kind: it.kind, layer: it.layer, name: it.name, path: it.path, source: null });
  }

  protected via(id: string): string {
    const it = this.effects().get(id);
    return it ? `${it.via.map((v) => v.type).join(' → ')} (${it.confidence})` : '';
  }
}
