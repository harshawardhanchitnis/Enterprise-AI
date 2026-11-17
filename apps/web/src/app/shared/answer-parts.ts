import type { Diagram, DiagramEdge, DiagramNode } from '../core/api';

export interface AnswerParts {
  before: string;
  block: string | null;   // the diagram block's lines, once complete
  pending: boolean;       // a diagram block has started but not finished streaming
  after: string;
}

const OPEN = /```diagram[^\n]*\n/i;

/** The answer text around its diagram block, so the page can draw the diagram in place. */
export function splitAnswer(text: string): AnswerParts {
  const open = OPEN.exec(text ?? '');
  if (!open) return { before: text ?? '', block: null, pending: false, after: '' };
  const start = open.index + open[0].length;
  const close = text.indexOf('```', start);
  if (close < 0) return { before: text.slice(0, open.index), block: null, pending: true, after: '' };
  return { before: text.slice(0, open.index), block: text.slice(start, close), pending: false,
           after: text.slice(close + 3).replace(/^\s*\n/, '') };
}

const norm = (s: string) => s.replace(/[`[\]"']/g, '').replace(/\s+/g, ' ').trim().toLowerCase();

/** The diagram block read in the page (unchecked), for answers saved without the server's checked diagram. */
export function parseDiagram(block: string): Diagram | null {
  const nodes = new Map<string, DiagramNode>();
  const edges: DiagramEdge[] = [];
  for (const raw of block.split('\n')) {
    const parts = raw.trim().split('|').map((p) => p.trim());
    if (parts[0]?.toUpperCase() === 'NODE' && parts[1]) {
      const id = norm(parts[1]);
      if (!nodes.has(id)) nodes.set(id, { id, label: parts[1].replace(/`/g, ''), kind: (parts[2] || 'object').toLowerCase() });
    } else if (parts[0]?.toUpperCase() === 'EDGE' && parts[1] && parts[2]) {
      for (const end of [parts[1], parts[2]]) {
        const id = norm(end);
        if (!nodes.has(id)) nodes.set(id, { id, label: end.replace(/`/g, ''), kind: 'object' });
      }
      if (norm(parts[1]) !== norm(parts[2])) edges.push({ src: norm(parts[1]), dst: norm(parts[2]), label: parts[3] ?? '' });
    }
  }
  return nodes.size >= 2 ? { nodes: [...nodes.values()].slice(0, 24), edges, origin: 'answer' } : null;
}
