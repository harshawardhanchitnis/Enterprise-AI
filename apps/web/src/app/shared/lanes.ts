import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';
import type { ImpactItem, Layer, MapEdge, MapNode } from '../core/api';

/** One graph across code, data, ETL and Power BI, drawn in lanes by layer. Every box and line comes from the
 * dependency graph; nothing is drawn by a model. */

export const LANES: Layer[] = ['code', 'api', 'data', 'etl', 'bi', 'doc'];
export const LANE_TITLES: Record<string, string> = {
  code: 'Code', api: 'API spec', data: 'Database', etl: 'ETL', bi: 'Power BI', doc: 'Docs',
};
const LANE_W = 252;
const BOX_W = 218;
const BOX_H = 32;
const ROW_H = 42;
const TOP = 40;

/** A box's label: the last two parts of a dotted name (a column's table and column, not its database and schema),
 * cut in the middle when long so that the end, which tells sibling columns apart, stays visible. */
export function boxLabel(name: string, max = 30): string {
  const parts = name.split('.');
  const short = parts.length > 2 ? parts.slice(-2).join('.') : name;
  if (short.length <= max) return short;
  const tail = Math.ceil((max - 1) * 0.55);
  return short.slice(0, max - 1 - tail) + '…' + short.slice(-tail);
}

interface Placed { node: MapNode; x: number; y: number; label: string; kind: string; cls: string; title: string }
interface Drawn { d: string; possible: boolean; title: string }

@Component({
  selector: 'eai-lanes',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (!nodes().length) {
      <p class="hint">Nothing to draw with these layers.</p>
    } @else {
      @if (zoomable()) {
        <div class="zoom-controls" role="group" aria-label="Diagram zoom">
          <button type="button" class="btn sm" aria-label="Zoom out" (click)="resize(-0.15)">−</button>
          <button type="button" class="btn sm" aria-label="Zoom in" (click)="resize(0.15)">+</button>
          <button type="button" class="btn sm" (click)="fitWidth(viewport.clientWidth)">Fit width</button>
        </div>
      }
      <div class="scroll" #viewport>
        <svg [attr.width]="layout().width * zoom()" [attr.height]="layout().height * zoom()"
             [attr.viewBox]="'0 0 ' + layout().width + ' ' + layout().height" role="img" aria-label="Dependency map">
          <defs>
            <marker [attr.id]="arrowId" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z" class="arrowhead" />
            </marker>
            <clipPath [attr.id]="clipId"><rect x="12" y="1" [attr.width]="boxW - 18" [attr.height]="boxH - 2" /></clipPath>
          </defs>
          @for (lane of layout().lanes; track lane.layer) {
            <g>
              <rect [attr.x]="lane.x + 4" y="4" [attr.width]="laneW - 8" [attr.height]="layout().height - 8" rx="12"
                    class="lane-bg" [class]="'lane-bg ' + lane.layer" />
              <circle [attr.cx]="lane.x + 22" cy="23" r="4" [class]="'lane-dot ' + lane.layer" />
              <text [attr.x]="lane.x + 32" y="27" class="lane-title">{{ lane.title }}</text>
            </g>
          }
          @for (e of layout().edges; track $index) {
            <path [attr.d]="e.d" class="edge" [class.possible]="e.possible" [attr.marker-end]="'url(#' + arrowId + ')'">
              <title>{{ e.title }}</title>
            </path>
          }
          @for (p of layout().placed; track p.node.id) {
            <g class="box" [class]="p.cls" [attr.transform]="'translate(' + p.x + ',' + p.y + ')'" tabindex="0"
               (click)="pick.emit(p.node)" (keydown.enter)="pick.emit(p.node)">
              <rect [attr.width]="boxW" [attr.height]="boxH" rx="8" class="frame" />
              <rect width="4" [attr.height]="boxH - 10" x="5" y="5" rx="2" [class]="'bar ' + p.node.layer" />
              <text x="15" y="20.5" [attr.clip-path]="'url(#' + clipId + ')'"><tspan class="kind">{{ p.kind }}</tspan> {{ p.label }}</text>
              <title>{{ p.title }}</title>
            </g>
          }
        </svg>
      </div>
    }
  `,
  styles: [`
    :host { display: block; }
    .zoom-controls { display: flex; gap: 4px; margin: 4px 0 8px; }
    .scroll { overflow: auto; border: 1px solid var(--line); border-radius: var(--radius); background:
      radial-gradient(circle at 1px 1px, #e3e9f4 1px, transparent 0) 0 0 / 18px 18px, var(--white); max-height: 620px; }
    svg { display: block; }
    .lane-bg { fill: rgba(242, 246, 254, .78); stroke: var(--line); }
    .lane-dot { fill: var(--layer-doc); }
    .lane-dot.code { fill: var(--layer-code); } .lane-dot.api { fill: var(--layer-api); } .lane-dot.data { fill: var(--layer-data); }
    .lane-dot.etl { fill: var(--layer-etl); } .lane-dot.bi { fill: var(--layer-bi); }
    .lane-title { font-size: 11px; font-weight: 700; letter-spacing: .1em; text-transform: uppercase; fill: var(--navy-800); }
    .edge { fill: none; stroke: #8fa3c4; stroke-width: 1.4; }
    .edge.possible { stroke-dasharray: 5 4; stroke: #b5c2d8; }
    .arrowhead { fill: #8fa3c4; }
    .box { cursor: pointer; outline: none; }
    .box .frame { fill: var(--white); stroke: var(--line-strong); stroke-width: 1; filter: drop-shadow(0 1px 1.5px rgba(10,31,71,.10)); }
    .box:hover .frame, .box:focus .frame { stroke: var(--blue-500); }
    .box.center .frame { fill: var(--gold-50); stroke: var(--gold-500); stroke-width: 2; }
    .box.selected .frame { stroke: var(--blue-600); stroke-width: 2; fill: var(--blue-50); }
    .box.schema .frame { stroke: #e3a79f; }
    .box.possible .frame { stroke-dasharray: 4 3; }
    .bar { fill: var(--layer-doc); }
    .bar.code { fill: var(--layer-code); } .bar.api { fill: var(--layer-api); } .bar.data { fill: var(--layer-data); }
    .bar.etl { fill: var(--layer-etl); } .bar.bi { fill: var(--layer-bi); }
    text { font-size: 12px; fill: var(--ink); }
    .kind { fill: var(--muted); font-size: 10.5px; }
  `],
})
export class Lanes {
  readonly nodes = input<MapNode[]>([]);
  readonly edges = input<MapEdge[]>([]);
  readonly center = input('');
  readonly effects = input<Map<string, ImpactItem>>(new Map());
  readonly selected = input<string | null>(null);
  readonly pick = output<MapNode>();
  readonly zoomable = input(false);
  protected readonly zoom = signal(1);

  protected resize(delta: number): void {
    this.zoom.update((z) => Math.max(0.25, Math.min(2, z + delta)));
  }

  protected fitWidth(width: number): void {
    this.zoom.set(Math.min(1, Math.max(0.1, width / this.layout().width)));
  }

  private static count = 0;
  protected readonly arrowId = `lanes-arrow-${++Lanes.count}`;
  protected readonly clipId = `lanes-clip-${Lanes.count}`;
  protected readonly laneW = LANE_W;
  protected readonly boxW = BOX_W;
  protected readonly boxH = BOX_H;

  protected readonly layout = computed(() => {
    const nodes = this.nodes();
    const center = this.center();
    const effects = this.effects();
    const selected = this.selected();
    const lanes = LANES.filter((l) => nodes.some((n) => n.layer === l));
    const pos = new Map<string, { x: number; y: number }>();
    const byLane: Record<string, MapNode[]> = {};
    for (const l of lanes) {
      byLane[l] = nodes.filter((n) => n.layer === l).sort((a, b) =>
        a.id === center ? -1 : b.id === center ? 1 : a.kind.localeCompare(b.kind) || a.name.localeCompare(b.name));
    }
    lanes.forEach((l, li) => byLane[l].forEach((n, ri) => pos.set(n.id, { x: 14 + li * LANE_W, y: TOP + ri * ROW_H })));
    const height = TOP + Math.max(1, ...lanes.map((l) => byLane[l].length)) * ROW_H + 12;
    const width = Math.max(1, lanes.length) * LANE_W + 4;
    const edges: Drawn[] = [];
    for (const e of this.edges()) {
      const a = pos.get(e.src);
      const b = pos.get(e.dst);
      if (!a || !b) continue;
      const sameLane = a.x === b.x;
      const x1 = a.x + (sameLane || b.x >= a.x ? BOX_W : 0);
      const x2 = b.x + (b.x > a.x ? 0 : BOX_W);
      const y1 = a.y + BOX_H / 2;
      const y2 = b.y + BOX_H / 2;
      const bend = sameLane ? 42 : Math.max(30, Math.abs(x2 - x1) / 2);
      const d = sameLane
        ? `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 + bend} ${y2}, ${x2} ${y2}`
        : `M ${x1} ${y1} C ${x1 + (x2 > x1 ? bend : -bend)} ${y1}, ${x2 - (x2 > x1 ? bend : -bend)} ${y2}, ${x2} ${y2}`;
      edges.push({ d, possible: e.confidence === 'possible', title: e.type + (e.confidence === 'possible' ? ' (possible)' : '') });
    }
    const placed: Placed[] = nodes.filter((n) => pos.has(n.id)).map((n) => {
      const eff = effects.get(n.id);
      const p = pos.get(n.id)!;
      return {
        node: n, x: p.x, y: p.y,
        label: boxLabel(n.name),
        kind: n.kind.replaceAll('_', ' '),
        cls: ['box', n.id === center ? 'center' : '', selected === n.id ? 'selected' : '', eff?.effect ?? '', eff?.confidence ?? '']
          .filter(Boolean).join(' '),
        title: `${n.kind} ${n.name}${eff ? ` · ${eff.effect === 'schema' ? 'may break' : 'rows change'} · ${eff.confidence}` : ''}`,
      };
    });
    return { lanes: lanes.map((l, li) => ({ layer: l, title: LANE_TITLES[l], x: li * LANE_W })), edges, placed, width, height };
  });
}
