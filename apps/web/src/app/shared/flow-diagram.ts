import {
  ChangeDetectionStrategy, Component, ElementRef, type OnDestroy, afterNextRender, computed, effect, inject, input,
  signal, untracked, viewChild,
} from '@angular/core';
import { Router } from '@angular/router';
import type { Diagram, DiagramNode } from '../core/api';
import { Icon } from './icon';

const W = 176;      // node width
const H = 46;       // node height
const COL = 84;     // gap between columns
const ROW = 20;     // gap between rows
const PAD = 24;
const MINI_W = 180; // minimap width (px)
const MAX_ROWS = 10; // a longer column wraps into sub-columns
const SUB_GAP = 26;  // gap between the sub-columns of one stage

const KIND_COLOR: Record<string, string | undefined> = {
  table: '#2f66d6', view: '#5b6fd8', procedure: '#c2410c', function: '#c2410c', script: '#7c3aed', package: '#7c3aed',
  job: '#7c3aed', etl: '#7c3aed', api: '#0f766e', class: '#0f766e', method: '#0f766e', file: '#64748b',
  database: '#0a1f47', model: '#b45309', measure: '#c9a227', report: '#d97706', page: '#d97706', metric: '#15803d',
  dbt_source: '#2f66d6', dbt_seed: '#2f66d6', dbt_model: '#5b6fd8',
};
const KIND_LABEL: Record<string, string | undefined> = {
  table: 'TABLE', view: 'VIEW', procedure: 'PROC', function: 'FN', script: 'SCRIPT', package: 'ETL', job: 'JOB',
  api: 'API', class: 'CLASS', method: 'METHOD', file: 'FILE', database: 'DB', model: 'MODEL', measure: 'MEASURE',
  report: 'REPORT', page: 'PAGE', metric: 'METRIC', dbt_source: 'DBT SOURCE', dbt_seed: 'DBT SEED', dbt_model: 'DBT MODEL',
};
const LAYER_LABEL: Record<string, string | undefined> = {
  data: 'Data', etl: 'ETL', bi: 'Power BI', code: 'Code', api: 'API', doc: 'Docs', ai: 'AI', other: 'Other',
};

interface Placed { node: DiagramNode; x: number; y: number }
interface Point { x: number; y: number }

const layerOf = (n: DiagramNode): string => n.layer || 'other';

/** Columns by longest path from the sources of the flow; nodes in a cycle fall back to their first column. */
export function layout(d: Diagram): { placed: Placed[]; width: number; height: number } {
  const ids = d.nodes.map((n) => n.id);
  const incoming = new Map<string, string[]>(ids.map((id) => [id, []]));
  for (const e of d.edges) if (incoming.has(e.dst) && incoming.has(e.src)) incoming.get(e.dst)!.push(e.src);
  const level = new Map<string, number>();
  const visiting = new Set<string>();
  const depth = (id: string): number => {
    if (level.has(id)) return level.get(id)!;
    if (visiting.has(id)) return 0;
    visiting.add(id);
    const parents = incoming.get(id) ?? [];
    const value = parents.length ? Math.max(...parents.map(depth)) + 1 : 0;
    visiting.delete(id);
    level.set(id, value);
    return value;
  };
  ids.forEach(depth);
  const columns: string[][] = [];
  for (const id of ids) (columns[level.get(id)!] ??= []).push(id);
  // A long column wraps into side-by-side sub-columns, so a stage with 40 tables is not 40 boxes tall.
  const shape = columns.map((col) => {
    const n = col?.length ?? 0;
    const subs = Math.max(1, Math.ceil(n / MAX_ROWS));
    return { subs, rows: Math.ceil(n / subs) };
  });
  const tallest = Math.max(1, ...shape.map((s) => s.rows));
  const height = PAD * 2 + tallest * H + (tallest - 1) * ROW;
  const byId = new Map(d.nodes.map((n) => [n.id, n]));
  const placed: Placed[] = [];
  const yOf = new Map<string, number>();
  let x = PAD;
  columns.forEach((raw, c) => {
    const col = raw ?? [];
    // Order each column by where its inputs sit (fewer crossing lines); the first keeps its own order.
    const bary = (id: string) => {
      const ys = (incoming.get(id) ?? []).map((p) => yOf.get(p)).filter((y): y is number => y !== undefined);
      return ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : Number.MAX_SAFE_INTEGER;
    };
    const ordered = c === 0 ? col : [...col].sort((a, b) => bary(a) - bary(b));
    const { subs, rows } = shape[c];
    const span = rows * H + (rows - 1) * ROW;
    const top = (height - span) / 2;
    ordered.forEach((id, k) => {
      const sub = Math.floor(k / rows), r = k % rows;
      const y = top + r * (H + ROW);
      yOf.set(id, y);
      placed.push({ node: byId.get(id)!, x: x + sub * (W + SUB_GAP), y });
    });
    x += subs * W + (subs - 1) * SUB_GAP + COL;
  });
  return { placed, width: x - COL + PAD, height };
}

export function toMermaid(d: Diagram): string {
  const key = new Map(d.nodes.map((n, i) => [n.id, `n${i}`]));
  const lines = ['flowchart LR'];
  for (const n of d.nodes) lines.push(`  ${key.get(n.id)}["${n.label.replace(/"/g, "'")}"]`);
  for (const e of d.edges) {
    if (!key.has(e.src) || !key.has(e.dst)) continue;
    const arrow = e.status === 'unconfirmed' ? '-.->' : '-->';
    lines.push(`  ${key.get(e.src)} ${arrow}${e.label ? `|${e.label.replace(/\|/g, '/')}|` : ''} ${key.get(e.dst)}`);
  }
  return lines.join('\n');
}

@Component({
  selector: 'eai-flow-diagram',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Icon],
  host: { '[class.full]': 'full()', '(document:keydown.escape)': 'full.set(false)' },
  template: `
    <div class="bar">
      <span class="title"><eai-icon name="lineage" [size]="14" /> {{ title() || (diagram().origin === 'graph' ? 'Diagram from the knowledge graph' : 'Diagram') }}</span>
      <span class="legend">
        <span><i class="solid"></i> confirmed in the graph</span>
        @if (unconfirmed()) { <span><i class="dashed"></i> not confirmed ({{ unconfirmed() }})</span> }
      </span>
      <span class="grow"></span>
      <button type="button" (click)="zoomBy(1.2)" aria-label="Zoom in" title="Zoom in">+</button>
      <button type="button" (click)="zoomBy(1 / 1.2)" aria-label="Zoom out" title="Zoom out">−</button>
      <button type="button" (click)="fit()" title="Fit to the frame's width">Fit</button>
      <button type="button" (click)="relayout()" [disabled]="!moved()" title="Put the boxes back where they were laid out">Reset</button>
      <button type="button" (click)="copy()" title="Copy as Mermaid">{{ copied() ? 'Copied' : 'Mermaid' }}</button>
      <button type="button" (click)="full.set(!full())" [attr.aria-pressed]="full()" [title]="full() ? 'Exit full screen (Esc)' : 'Full screen'">
        {{ full() ? 'Close' : 'Expand' }}</button>
    </div>
    @if (diagram().replaced) {
      <p class="anchor-note">{{ diagram().replaced }}</p>
    } @else if (diagram().missing?.length) {
      <p class="anchor-note">Not shown in this diagram, though the question names it: {{ diagram().missing!.join(', ') }}</p>
    }
    @if (layers().length > 1) {
      <div class="layers" role="group" aria-label="Layers shown">
        @for (l of layers(); track l.id) {
          <button type="button" class="layer-chip" [class.off]="hidden().has(l.id)" [attr.aria-pressed]="!hidden().has(l.id)"
                  (click)="toggleLayer(l.id)">{{ l.label }} <small>{{ l.count }}</small></button>
        }
        <span class="hint">Drag a box to move it; click one to open it in Estate lineage.</span>
      </div>
    }
    <div class="stage">
      <div class="viewport" #viewport (wheel)="wheel($event)" (pointerdown)="down($event)" (pointermove)="move($event)"
           (pointerup)="up($event)" (pointerleave)="cancel()" (scroll)="onScroll()" [class.dragging]="panning()"
           [style.max-height]="full() ? null : maxHeight()">
        <svg [attr.viewBox]="'0 0 ' + size().width + ' ' + size().height" [attr.width]="size().width * zoom()"
             [attr.height]="size().height * zoom()" role="img" [attr.aria-label]="ariaLabel()">
          <defs>
            <marker id="arrow-ok" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M0 0L10 5L0 10z" fill="#5b6b8c" />
            </marker>
            <marker id="arrow-maybe" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M0 0L10 5L0 10z" fill="#b8a46a" />
            </marker>
          </defs>
          @for (e of paths(); track $index) {
            <path [attr.d]="e.d" fill="none" [attr.stroke]="e.ok ? '#5b6b8c' : '#b8a46a'" stroke-width="1.6"
                  [attr.stroke-dasharray]="e.ok ? null : '5 4'" [attr.marker-end]="e.ok ? 'url(#arrow-ok)' : 'url(#arrow-maybe)'">
              <title>{{ e.title }}</title>
            </path>
            @if (e.label && paths().length <= 14) {
              <text [attr.x]="e.lx" [attr.y]="e.ly" class="elabel" text-anchor="middle">{{ e.label }}</text>
            }
          }
          @for (p of placedNodes(); track p.node.id) {
            <g class="node" [class.link]="!!p.node.node_id" [class.grabbed]="drag()?.id === p.node.id"
               [attr.transform]="'translate(' + p.x + ',' + p.y + ')'" [attr.data-id]="p.node.id"
               (keydown.enter)="open(p.node)" [attr.tabindex]="p.node.node_id ? 0 : null" [attr.role]="p.node.node_id ? 'link' : null">
              <title>{{ p.node.label }}{{ p.node.node_id ? ' · drag to move, click to open in Estate lineage' : ' · not found in the index' }}</title>
              <rect [attr.width]="w" [attr.height]="h" rx="9" class="frame" [class.unknown]="!p.node.node_id" />
              <rect x="0" y="0" width="5" [attr.height]="h" rx="2" [attr.fill]="color(p.node.kind)" />
              <text x="14" y="17" class="kind" [attr.fill]="color(p.node.kind)">{{ kindLabel(p.node.kind) }}</text>
              <text x="14" y="34" class="label">{{ short(p.node.label) }}</text>
            </g>
          }
        </svg>
      </div>
      @if (mini(); as m) {
        <svg class="minimap" [attr.width]="m.w" [attr.height]="m.h" (pointerdown)="jump($event, m.scale)" role="img"
             aria-label="Minimap: click to move the view">
          <rect x="0" y="0" [attr.width]="m.w" [attr.height]="m.h" class="mini-bg" />
          @for (p of placedNodes(); track p.node.id) {
            <rect [attr.x]="p.x * m.scale" [attr.y]="p.y * m.scale" [attr.width]="w * m.scale" [attr.height]="h * m.scale"
                  [attr.fill]="color(p.node.kind)" opacity=".75" />
          }
          <rect [attr.x]="m.vx" [attr.y]="m.vy" [attr.width]="m.vw" [attr.height]="m.vh" class="mini-view" />
        </svg>
      }
    </div>
  `,
  styles: [`
    :host { display: block; margin: 14px 0 16px; border: 1px solid var(--line); border-radius: 14px; background: #fbfcff; overflow: hidden; }
    :host(.full) { position: fixed; inset: 18px; z-index: 80; margin: 0; display: flex; flex-direction: column;
      box-shadow: 0 30px 80px -20px rgba(6, 20, 48, .55); }
    :host(.full) .stage { flex: 1; min-height: 0; }
    :host(.full) .viewport { height: 100%; }
    .bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 8px 12px; border-bottom: 1px solid var(--line); background: var(--white); font-size: 12px; }
    .title { display: inline-flex; align-items: center; gap: 6px; font-weight: 700; color: var(--navy-900); }
    .legend { display: inline-flex; gap: 12px; color: var(--muted); }
    .legend i { display: inline-block; width: 18px; height: 0; border-top: 2px solid #5b6b8c; vertical-align: middle; margin-right: 4px; }
    .legend i.dashed { border-top: 2px dashed #b8a46a; }
    .grow { flex: 1; }
    .anchor-note { margin: 4px 0 0; font-size: 12px; color: var(--muted); }
    .bar button { border: 1px solid var(--line); background: var(--white); border-radius: 7px; padding: 3px 9px; font-size: 12px;
      color: var(--navy-800); cursor: pointer; min-width: 30px; }
    .bar button:hover:not(:disabled) { border-color: var(--blue-500); color: var(--blue-600); }
    .bar button:disabled { opacity: .45; cursor: default; }
    .layers { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; padding: 6px 12px; border-bottom: 1px solid var(--line); background: var(--white); }
    .layer-chip { border: 1px solid var(--line); background: var(--canvas); border-radius: 999px; padding: 2px 10px; font-size: 11.5px;
      font-weight: 600; color: var(--navy-800); cursor: pointer; }
    .layer-chip small { color: var(--muted); font-weight: 600; margin-left: 2px; }
    .layer-chip.off { opacity: .45; text-decoration: line-through; }
    .layers .hint { margin-left: auto; font-size: 11.5px; color: var(--muted); }
    .stage { position: relative; }
    .viewport { cursor: grab; overflow: auto; touch-action: none; }
    .viewport.dragging { cursor: grabbing; }
    svg { display: block; }
    .frame { fill: #fff; stroke: #cfd8ea; stroke-width: 1.2; }
    .frame.unknown { stroke-dasharray: 4 3; fill: #fbfaf5; }
    .node { cursor: grab; }
    .node.grabbed { cursor: grabbing; }
    .node.grabbed .frame { stroke: var(--gold-500); stroke-width: 2; }
    .node.link:hover .frame, .node.link:focus .frame { stroke: var(--blue-500); stroke-width: 2; }
    .node:focus { outline: none; }
    .kind { font: 700 9px/1 Inter, system-ui, sans-serif; letter-spacing: .08em; pointer-events: none; }
    .label { font: 600 12px/1 Inter, system-ui, sans-serif; fill: #0a1f47; pointer-events: none; }
    .elabel { font: 500 10px/1 Inter, system-ui, sans-serif; fill: #6b7896; paint-order: stroke; stroke: #fbfcff; stroke-width: 4px; }
    .minimap { position: absolute; right: 10px; bottom: 10px; border: 1px solid var(--line-strong); border-radius: 8px; background: #fff;
      box-shadow: 0 8px 20px -10px rgba(10, 31, 71, .4); cursor: pointer; }
    .mini-bg { fill: #f7f9fd; }
    .mini-view { fill: rgba(47, 102, 214, .08); stroke: var(--blue-500); stroke-width: 1.5; }
  `],
})
export class FlowDiagram implements OnDestroy {
  readonly diagram = input.required<Diagram>();
  readonly title = input('');
  readonly maxHeight = input('540px');
  readonly autoFit = input(false); // open a wide diagram fitted to the frame's width
  private readonly router = inject(Router);
  protected readonly w = W;
  protected readonly h = H;
  protected readonly zoom = signal(1);
  protected readonly panning = signal(false);
  protected readonly copied = signal(false);
  protected readonly full = signal(false);
  protected readonly moved = signal(false);
  protected readonly hidden = signal<ReadonlySet<string>>(new Set());
  protected readonly drag = signal<{ id: string; sx: number; sy: number; ox: number; oy: number; moved: boolean } | null>(null);
  private readonly positions = signal<Record<string, Point>>({});
  private readonly view = signal({ left: 0, top: 0, width: 0, height: 0 });
  private readonly viewport = viewChild<ElementRef<HTMLElement>>('viewport');
  private last: Point | null = null;
  private resize?: ResizeObserver;

  protected readonly base = computed(() => layout(this.diagram()));
  protected readonly layers = computed(() => {
    const counts = new Map<string, number>();
    for (const n of this.diagram().nodes) counts.set(layerOf(n), (counts.get(layerOf(n)) ?? 0) + 1);
    return [...counts].map(([id, count]) => ({ id, count, label: LAYER_LABEL[id] ?? id }));
  });
  protected readonly placedNodes = computed<Placed[]>(() => {
    const pos = this.positions();
    const hide = this.hidden();
    return this.base().placed.filter((p) => !hide.has(layerOf(p.node)))
      .map((p) => ({ node: p.node, ...(pos[p.node.id] ?? { x: p.x, y: p.y }) }));
  });
  protected readonly size = computed(() => {
    const nodes = this.placedNodes();
    if (!nodes.length) return { width: this.base().width, height: this.base().height };
    return { width: Math.max(...nodes.map((p) => p.x)) + W + PAD, height: Math.max(...nodes.map((p) => p.y)) + H + PAD };
  });
  protected readonly unconfirmed = computed(() => this.diagram().edges.filter((e) => e.status === 'unconfirmed').length);
  protected readonly ariaLabel = computed(() =>
    `Diagram of ${this.diagram().nodes.length} objects: ` + this.diagram().edges.slice(0, 40)
      .map((e) => `${this.labelOf(e.src)} to ${this.labelOf(e.dst)}${e.label ? ` (${e.label})` : ''}`).join('; '));
  protected readonly paths = computed(() => {
    const at = new Map(this.placedNodes().map((p) => [p.node.id, p]));
    return this.diagram().edges.flatMap((e) => {
      const a = at.get(e.src), b = at.get(e.dst);
      if (!a || !b) return [];
      const forward = b.x > a.x + W / 2;
      const x1 = forward ? a.x + W : a.x + W / 2, y1 = forward ? a.y + H / 2 : a.y + H;
      const x2 = forward ? b.x : b.x + W / 2, y2 = forward ? b.y + H / 2 : b.y;
      const mid = (x1 + x2) / 2;
      const d = forward ? `M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2 - 2},${y2}`
                        : `M${x1},${y1} C${x1},${y1 + 30} ${x2},${y2 - 30} ${x2},${y2 - 2}`;
      const title = `${a.node.label} → ${b.node.label}${e.label ? ` (${e.label})` : ''}` +
        (e.status === 'unconfirmed' ? ' · not confirmed in the graph' : e.status ? ' · confirmed in the graph' : '');
      return [{ d, ok: e.status !== 'unconfirmed', label: (e.label ?? '').slice(0, 22), lx: mid, ly: (y1 + y2) / 2 - 5, title }];
    });
  });
  /** A minimap when the diagram is larger than its frame. */
  protected readonly mini = computed(() => {
    const v = this.view(), s = this.size(), z = this.zoom();
    if (!v.width || (s.width * z <= v.width + 4 && s.height * z <= v.height + 4)) return null;
    const scale = MINI_W / s.width;
    return { w: MINI_W, h: Math.max(30, s.height * scale), scale,
             vx: (v.left / z) * scale, vy: (v.top / z) * scale, vw: (v.width / z) * scale, vh: (v.height / z) * scale };
  });

  constructor() {
    effect(() => {
      this.diagram();
      untracked(() => {  // a new diagram starts from its own layout
        this.positions.set({});
        this.hidden.set(new Set());
        this.moved.set(false);
        if (this.autoFit()) queueMicrotask(() => this.fit());
      });
    });
    afterNextRender(() => {
      const el = this.viewport()?.nativeElement;
      if (!el) return;
      this.onScroll();
      if (typeof ResizeObserver === 'undefined') return;  // test environments (jsdom) have none
      this.resize = new ResizeObserver(() => this.onScroll());
      this.resize.observe(el);
    });
  }

  ngOnDestroy(): void {
    this.resize?.disconnect();
  }

  private labelOf(id: string): string {
    return this.diagram().nodes.find((n) => n.id === id)?.label ?? id;
  }

  protected color(kind: string): string {
    return KIND_COLOR[kind] ?? '#64748b';
  }

  protected kindLabel(kind: string): string {
    return KIND_LABEL[kind] ?? kind.toUpperCase().slice(0, 8);
  }

  protected short(label: string): string {
    return label.length > 24 ? label.slice(0, 23) + '…' : label;
  }

  protected toggleLayer(id: string): void {
    this.hidden.update((h) => {
      const next = new Set(h);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  }

  protected relayout(): void {
    this.positions.set({});
    this.moved.set(false);
  }

  protected onScroll(): void {
    const el = this.viewport()?.nativeElement;
    if (el) this.view.set({ left: el.scrollLeft, top: el.scrollTop, width: el.clientWidth, height: el.clientHeight });
  }

  protected zoomBy(f: number): void {
    this.zoom.update((z) => Math.min(2.5, Math.max(0.25, z * f)));
    queueMicrotask(() => this.onScroll());
  }

  /** Shrink a wide diagram to the frame's width (never enlarge it past its natural size). */
  protected fit(): void {
    const width = this.viewport()?.nativeElement.clientWidth ?? 0;
    this.zoom.set(width ? Math.min(1, Math.max(0.25, (width - 4) / this.size().width)) : 1);
    queueMicrotask(() => this.onScroll());
  }

  protected wheel(e: WheelEvent): void {
    if (!e.ctrlKey && !e.metaKey) return; // plain scrolling keeps scrolling the conversation
    e.preventDefault();
    this.zoomBy(e.deltaY < 0 ? 1.1 : 1 / 1.1);
  }

  protected down(e: PointerEvent): void {
    const g = (e.target as Element).closest('g.node');
    const id = g?.getAttribute('data-id');
    if (id) {  // grab a box
      const p = this.placedNodes().find((n) => n.node.id === id);
      if (!p) return;
      this.drag.set({ id, sx: e.clientX, sy: e.clientY, ox: p.x, oy: p.y, moved: false });
      try {
        (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
      } catch {
        /* no active pointer with that ID: dragging still works inside the frame */
      }
      return;
    }
    this.panning.set(true);
    this.last = { x: e.clientX, y: e.clientY };
  }

  protected move(e: PointerEvent): void {
    const d = this.drag();
    if (d) {
      const dx = (e.clientX - d.sx) / this.zoom(), dy = (e.clientY - d.sy) / this.zoom();
      if (!d.moved && Math.hypot(dx, dy) < 3) return;
      if (!d.moved) this.drag.set({ ...d, moved: true });
      this.positions.update((pos) => ({ ...pos, [d.id]: { x: Math.max(4, d.ox + dx), y: Math.max(4, d.oy + dy) } }));
      this.moved.set(true);
      return;
    }
    const el = this.viewport()?.nativeElement;
    if (!this.panning() || !this.last || !el) return;
    el.scrollLeft -= e.clientX - this.last.x;
    el.scrollTop -= e.clientY - this.last.y;
    this.last = { x: e.clientX, y: e.clientY };
  }

  protected up(e: PointerEvent): void {
    const d = this.drag();
    try {
      (e.currentTarget as Element).releasePointerCapture?.(e.pointerId);
    } catch {
      /* the pointer was not captured */
    }
    if (d && !d.moved) {
      const node = this.diagram().nodes.find((n) => n.id === d.id);
      if (node) this.open(node);
    }
    this.cancel();
  }

  protected cancel(): void {
    this.drag.set(null);
    this.panning.set(false);
    this.last = null;
  }

  protected jump(e: PointerEvent, scale: number): void {
    const el = this.viewport()?.nativeElement;
    if (!el) return;
    const box = (e.currentTarget as Element).getBoundingClientRect();
    const x = (e.clientX - box.left) / scale, y = (e.clientY - box.top) / scale;
    el.scrollLeft = x * this.zoom() - el.clientWidth / 2;
    el.scrollTop = y * this.zoom() - el.clientHeight / 2;
    this.onScroll();
  }

  protected open(n: DiagramNode): void {
    if (!n.node_id) return;
    this.full.set(false);
    void this.router.navigate(['/lineage'], { queryParams: { target: n.node_id } });
  }

  protected async copy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(toMermaid(this.diagram()));
      this.copied.set(true);
      setTimeout(() => this.copied.set(false), 1600);
    } catch {
      /* clipboard blocked: nothing to do */
    }
  }
}
