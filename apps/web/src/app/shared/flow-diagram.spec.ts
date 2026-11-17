import type { Diagram } from '../core/api';
import { layout, toMermaid } from './flow-diagram';

const node = (id: string, kind = 'table', layer = 'data') => ({ id, label: id, kind, layer, node_id: null });

describe('flow diagram layout', () => {
  it('places each object one column after its inputs', () => {
    const d: Diagram = {
      nodes: [node('src.a'), node('dw.fact'), node('bi.v', 'view'), node('Report', 'report', 'bi')],
      edges: [{ src: 'src.a', dst: 'dw.fact', label: 'loads' }, { src: 'dw.fact', dst: 'bi.v', label: 'read by' },
        { src: 'bi.v', dst: 'Report', label: 'used by' }],
    } as Diagram;
    const { placed } = layout(d);
    const x = Object.fromEntries(placed.map((p) => [p.node.id, p.x]));
    expect(x['src.a']).toBeLessThan(x['dw.fact']);
    expect(x['dw.fact']).toBeLessThan(x['bi.v']);
    expect(x['bi.v']).toBeLessThan(x['Report']);
    expect(toMermaid(d)).toContain('flowchart LR');
  });

  it('wraps a long column into side-by-side sub-columns instead of one tall stack', () => {
    const sources = Array.from({ length: 37 }, (_, i) => node(`src.t${i}`));
    const d: Diagram = {
      nodes: [...sources, node('dw.fact')],
      edges: sources.map((s) => ({ src: s.id, dst: 'dw.fact', label: 'loads' })),
    } as Diagram;
    const { placed, height } = layout(d);
    const firstColumn = placed.filter((p) => p.node.id.startsWith('src.'));
    expect(new Set(firstColumn.map((p) => p.x)).size).toBe(4); // 37 tables, at most 10 rows each
    expect(new Set(firstColumn.map((p) => p.y)).size).toBeLessThanOrEqual(10);
    expect(height).toBeLessThan(10 * 46 + 9 * 20 + 2 * 24 + 1);
  });
});
