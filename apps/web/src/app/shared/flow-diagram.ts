import { ChangeDetectionStrategy, Component, ElementRef, computed, inject, input, signal, viewChild } from '@angular/core';
import { Router } from '@angular/router';
import type { Diagram, DiagramNode } from '../core/api';
import { Icon } from './icon';

const W = 176;      // node width
const H = 46;       // node height
const COL = 84;     // gap between columns
const ROW = 20;     // gap between rows
const PAD = 24;

const KIND_COLOR: Record<string, string | undefined> = {
  table: '#2f66d6', view: '#5b6fd8', procedure: '#c2410c', function: '#c2410c', script: '#7c3aed', package: '#7c3aed',
  job: '#7c3aed', etl: '#7c3aed', api: '#0f766e', class: '#0f766e', method: '#0f766e', file: '#64748b',
  database: '#0a1f47', model: '#b45309', measure: '#c9a227', report: '#d97706', page: '#d97706', metric: '#15803d',
};
const KIND_LABEL: Record<string, string | undefined> = {
  table: 'TABLE', view: 'VIEW', procedure: 'PROC', function: 'FN', script: 'SCRIPT', package: 'ETL', job: 'JOB',
  api: 'API', class: 'CLASS', method: 'METHOD', file: 'FILE', database: 'DB', model: 'MODEL', measure: 'MEASURE',
  report: 'REPORT', page: 'PAGE', metric: 'METRIC',
};

interface Placed { node: DiagramNode; x: number; y: number }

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
  const tallest = Math.max(1, ...columns.map((c) => c?.length ?? 0));
  const height = PAD * 2 + tallest * H + (tallest - 1) * ROW;
  const byId = new Map(d.nodes.map((n) => [n.id, n]));
  const placed: Placed[] = [];
  columns.forEach((col, c) => {
    const span = col.length * H + (col.length - 1) * ROW;
    const top = (height - span) / 2;
    col.forEach((id, r) => placed.push({ node: byId.get(id)!, x: PAD + c * (W + COL), y: top + r * (H + ROW) }));
  });
  return { placed, width: PAD * 2 + columns.length * W + (columns.length - 1) * COL, height };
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
  template: `
    <div class="bar">
      <span class="title"><eai-icon name="lineage" [size]="14" /> {{ diagram().origin === 'graph' ? 'Diagram from the knowledge graph' : 'Diagram' }}</span>
      <span class="legend">
        <span><i class="solid"></i> confirmed in the graph</span>
        @if (unconfirmed()) { <span><i class="dashed"></i> not confirmed ({{ unconfirmed() }})</span> }
      </span>
      <span class="grow"></span>
      <button type="button" (click)="zoomBy(1.2)" aria-label="Zoom in" title="Zoom in">+</button>
      <button type="button" (click)="zoomBy(1 / 1.2)" aria-label="Zoom out" title="Zoom out">−</button>
      <button type="button" (click)="fit()" title="Fit to view">Fit</button>
      <button type="button" (click)="copy()" title="Copy as Mermaid">{{ copied() ? 'Copied' : 'Mermaid' }}</button>
    </div>
    <div class="viewport" #viewport (wheel)="wheel($event)" (pointerdown)="down($event)" (pointermove)="move($event)"
         (pointerup)="up()" (pointerleave)="up()" [class.dragging]="dragging()">
      <svg [attr.viewBox]="'0 0 ' + box().width + ' ' + box().height" [attr.width]="box().width * zoom()"
           [attr.height]="box().height * zoom()" role="img" [attr.aria-label]="ariaLabel()">
        <defs>
          <marker id="arrow-ok" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0 0L10 5L0 10z" fill="#5b6b8c" />
          </marker>
          <marker id="arrow-maybe" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0 0L10 5L0 10z" fill="#b8a46a" />
          </marker>
        </defs>
        <g>
          @for (e of paths(); track $index) {
            <path [attr.d]="e.d" fill="none" [attr.stroke]="e.ok ? '#5b6b8c' : '#b8a46a'" stroke-width="1.6"
                  [attr.stroke-dasharray]="e.ok ? null : '5 4'" [attr.marker-end]="e.ok ? 'url(#arrow-ok)' : 'url(#arrow-maybe)'">
              <title>{{ e.title }}</title>
            </path>
            @if (e.label && paths().length <= 14) {
              <text [attr.x]="e.lx" [attr.y]="e.ly" class="elabel" text-anchor="middle">{{ e.label }}</text>
            }
          }
          @for (p of box().placed; track p.node.id) {
            <g class="node" [class.link]="!!p.node.node_id" [attr.transform]="'translate(' + p.x + ',' + p.y + ')'"
               (click)="open(p.node)" (keydown.enter)="open(p.node)" [attr.tabindex]="p.node.node_id ? 0 : null"
               [attr.role]="p.node.node_id ? 'link' : null">
              <title>{{ p.node.label }}{{ p.node.node_id ? ' · open in Estate lineage' : ' · not found in the index' }}</title>
              <rect [attr.width]="w" [attr.height]="h" rx="9" class="frame" [class.unknown]="!p.node.node_id" />
              <rect x="0" y="0" width="5" [attr.height]="h" rx="2" [attr.fill]="color(p.node.kind)" />
              <text x="14" y="17" class="kind" [attr.fill]="color(p.node.kind)">{{ kindLabel(p.node.kind) }}</text>
              <text x="14" y="34" class="label">{{ short(p.node.label) }}</text>
            </g>
          }
        </g>
      </svg>
    </div>
  `,
  styles: [`
    :host { display: block; margin: 14px 0 16px; border: 1px solid var(--line); border-radius: 14px; background: #fbfcff; overflow: hidden; }
    .bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 8px 12px; border-bottom: 1px solid var(--line); background: var(--white); font-size: 12px; }
    .title { display: inline-flex; align-items: center; gap: 6px; font-weight: 700; color: var(--navy-900); }
    .legend { display: inline-flex; gap: 12px; color: var(--muted); }
    .legend i { display: inline-block; width: 18px; height: 0; border-top: 2px solid #5b6b8c; vertical-align: middle; margin-right: 4px; }
    .legend i.dashed { border-top: 2px dashed #b8a46a; }
    .grow { flex: 1; }
    .bar button { border: 1px solid var(--line); background: var(--white); border-radius: 7px; padding: 3px 9px; font-size: 12px;
      color: var(--navy-800); cursor: pointer; min-width: 30px; }
    .bar button:hover { border-color: var(--blue-500); color: var(--blue-600); }
    .viewport { cursor: grab; overflow: auto; max-height: 540px; }
    .viewport.dragging { cursor: grabbing; }
    svg { display: block; }
    .frame { fill: #fff; stroke: #cfd8ea; stroke-width: 1.2; }
    .frame.unknown { stroke-dasharray: 4 3; fill: #fbfaf5; }
    .node.link { cursor: pointer; }
    .node.link:hover .frame, .node.link:focus .frame { stroke: var(--blue-500); stroke-width: 2; }
    .node:focus { outline: none; }
    .kind { font: 700 9px/1 Inter, system-ui, sans-serif; letter-spacing: .08em; }
    .label { font: 600 12px/1 Inter, system-ui, sans-serif; fill: #0a1f47; }
    .elabel { font: 500 10px/1 Inter, system-ui, sans-serif; fill: #6b7896; paint-order: stroke; stroke: #fbfcff; stroke-width: 4px; }
  `],
})
export class FlowDiagram {
  readonly diagram = input.required<Diagram>();
  private readonly router = inject(Router);
  protected readonly w = W;
  protected readonly h = H;
  protected readonly zoom = signal(1);
  protected readonly dragging = signal(false);
  private readonly viewport = viewChild<ElementRef<HTMLElement>>('viewport');
  protected readonly copied = signal(false);
  private last: { x: number; y: number } | null = null;

  protected readonly box = computed(() => layout(this.diagram()));
  protected readonly unconfirmed = computed(() => this.diagram().edges.filter((e) => e.status === 'unconfirmed').length);
  protected readonly ariaLabel = computed(() =>
    `Diagram of ${this.diagram().nodes.length} objects: ` + this.diagram().edges
      .map((e) => `${this.labelOf(e.src)} to ${this.labelOf(e.dst)}${e.label ? ` (${e.label})` : ''}`).join('; '));
  protected readonly paths = computed(() => {
    const at = new Map(this.box().placed.map((p) => [p.node.id, p]));
    return this.diagram().edges.flatMap((e) => {
      const a = at.get(e.src), b = at.get(e.dst);
      if (!a || !b) return [];
      const forward = b.x > a.x;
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

  protected zoomBy(f: number): void {
    this.zoom.update((z) => Math.min(2.5, Math.max(0.4, z * f)));
  }

  /** Shrink a wide diagram to the frame's width (never enlarge it past its natural size). */
  protected fit(): void {
    const width = this.viewport()?.nativeElement.clientWidth ?? 0;
    this.zoom.set(width ? Math.min(1, Math.max(0.4, (width - 4) / this.box().width)) : 1);
  }

  protected wheel(e: WheelEvent): void {
    if (!e.ctrlKey && !e.metaKey) return; // plain scrolling keeps scrolling the conversation
    e.preventDefault();
    this.zoomBy(e.deltaY < 0 ? 1.1 : 1 / 1.1);
  }

  protected down(e: PointerEvent): void {
    if ((e.target as Element).closest('.node.link')) return;
    this.dragging.set(true);
    this.last = { x: e.clientX, y: e.clientY };
  }

  protected move(e: PointerEvent): void {
    const el = this.viewport()?.nativeElement;
    if (!this.dragging() || !this.last || !el) return;
    el.scrollLeft -= e.clientX - this.last.x;
    el.scrollTop -= e.clientY - this.last.y;
    this.last = { x: e.clientX, y: e.clientY };
  }

  protected up(): void {
    this.dragging.set(false);
    this.last = null;
  }

  protected open(n: DiagramNode): void {
    if (n.node_id) void this.router.navigate(['/lineage'], { queryParams: { target: n.node_id } });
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
