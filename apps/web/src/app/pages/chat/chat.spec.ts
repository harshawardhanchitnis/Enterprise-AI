import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { Chat } from './chat';
import { type ChatMessage, ChatService, fromStored } from '../../core/chat.service';
import { groupByDate } from '../../layout/shell';
import { parseDiagram, splitAnswer } from '../../shared/answer-parts';
import { layout, toMermaid } from '../../shared/flow-diagram';
import type { Citations, Diagram } from '../../core/api';

const citations: Citations = {
  cited: [{ handle: 'S1', passage_id: 'p1', symbol: 'dw.fact_sales', path: 'load.sql', start_line: 1, end_line: 9 }],
  unknown: [], claims: 2, cited_claims: 2, coverage: 1, valid: true,
  support: { status: 'unsupported', problems: ['[S1] does not show the row count.'] },
};
const diagram: Diagram = {
  origin: 'answer', confirmed: 1,
  nodes: [{ id: 'a', label: 'src.orders', kind: 'table', node_id: 'data:table:src.orders' },
          { id: 'b', label: 'dw.fact_sales', kind: 'table', node_id: null }],
  edges: [{ src: 'a', dst: 'b', label: 'loads', status: 'unconfirmed' }],
};

async function render(messages: ChatMessage[]) {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ conversations: [] }), { status: 200 })));
  TestBed.configureTestingModule({ providers: [provideRouter([])] });
  const chat = TestBed.inject(ChatService);
  const fixture = TestBed.createComponent(Chat);
  await fixture.whenStable();
  chat.messages.set(messages);
  await fixture.whenStable();
  return { fixture, element: fixture.nativeElement as HTMLElement, chat };
}

describe('Chat page', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('shows a partial answer with its real counts and the flagged source check', async () => {
    const { element } = await render([
      { role: 'user', content: 'List 10 main tables' },
      { role: 'assistant', content: 'Here are eight [S1].', citations, model: 'm', elapsedMs: 12000,
        coverage: { status: 'partial', requested: 10, selected: 10, covered: 8, missing_assets: ['dw.depot', 'dw.calendar'] } },
    ]);
    expect(element.querySelector('.answer-incomplete')?.textContent).toContain('8 of 10');
    expect(element.querySelector('.answer-incomplete')?.textContent).toContain('dw.depot, dw.calendar');
    expect(element.querySelector('.review.warn')?.textContent).toContain('Some claims need review');
    expect(element.querySelector('.problems')?.textContent).toContain('does not show the row count');
  });

  it('does not invent zero counts when coverage has no counters', async () => {
    const { element } = await render([
      { role: 'user', content: 'q' }, { role: 'assistant', content: 'a', coverage: { status: 'partial' } },
    ]);
    expect(element.querySelector('.answer-incomplete')?.textContent).toContain('Partial answer.');
    expect(element.querySelector('.answer-incomplete')?.textContent).not.toContain('0 of 0');
  });

  it('draws the checked diagram in place of the diagram block', async () => {
    const text = 'The flow.\n\n```diagram\nNODE|src.orders|table\nEDGE|src.orders|dw.fact_sales|loads\n```\nAfter the diagram.';
    const { element } = await render([{ role: 'user', content: 'q' }, { role: 'assistant', content: text, diagram }]);
    expect(element.querySelector('eai-flow-diagram')).not.toBeNull();
    expect(element.textContent).not.toContain('NODE|');
    expect(element.textContent).toContain('After the diagram.');
    expect(element.querySelector('eai-flow-diagram')?.textContent).toContain('not confirmed (1)');
  });

  it('opens a cited source in the side panel', async () => {
    const { fixture, element } = await render([{ role: 'user', content: 'q' }, {
      role: 'assistant', content: 'Loaded nightly [S1].', citations,
      passages: [{ handle: 'S1', id: 'p1', source: 's', path: 'load.sql', layer: 'data', kind: 'statement', symbol: 'load.sql',
                   start_line: 3, end_line: 9, commit: null, commit_date: null, score: 1, ranks: {}, excerpt: 'INSERT INTO dw.fact_sales' }],
    }]);
    (element.querySelector('a[href="#cite-S1"]') as HTMLAnchorElement).click();
    await fixture.whenStable();
    expect(element.querySelector('.drawer pre')?.textContent).toContain('INSERT INTO dw.fact_sales');
    expect(element.querySelector('.drawer .cited-note')).not.toBeNull();
  });

  it('shows suggestions on a new chat', async () => {
    const { element } = await render([]);
    expect(element.querySelector('.welcome h2')?.textContent).toContain('How can I help');
  });
});

describe('answer parts and diagrams', () => {
  it('splits an answer around a finished or streaming diagram block', () => {
    const done = splitAnswer('Intro\n```diagram\nNODE|a|table\n```\nOutro');
    expect(done).toEqual({ before: 'Intro\n', block: 'NODE|a|table\n', pending: false, after: 'Outro' });
    const streaming = splitAnswer('Intro\n```diagram\nNODE|a|ta');
    expect(streaming.pending).toBe(true);
    expect(streaming.before).toBe('Intro\n');
    expect(splitAnswer('No diagram').block).toBeNull();
  });

  it('reads a diagram block and lays it out left to right by flow', () => {
    const d = parseDiagram('NODE|src.orders|table\nNODE|bi.v_sales|view\nEDGE|src.orders|dw.fact_sales|loads\nEDGE|dw.fact_sales|bi.v_sales|read by')!;
    expect(d.nodes.map((n) => n.label)).toEqual(['src.orders', 'bi.v_sales', 'dw.fact_sales']);
    const x = new Map(layout(d).placed.map((p) => [p.node.label, p.x]));
    expect(x.get('src.orders')! < x.get('dw.fact_sales')!).toBe(true);
    expect(x.get('dw.fact_sales')! < x.get('bi.v_sales')!).toBe(true);
    expect(toMermaid(diagram)).toContain('-.->|loads|');
  });
});

describe('conversation history', () => {
  it('groups conversations by date like chat apps do', () => {
    const now = new Date('2026-11-17T15:00:00').getTime();
    const at = (hoursAgo: number) => (now - hoursAgo * 3_600_000) / 1000;
    const groups = groupByDate([
      { id: 'a', title: 'today', created: at(1), updated: at(1), messages: 2 },
      { id: 'b', title: 'yesterday', created: at(20), updated: at(20), messages: 2 },
      { id: 'c', title: 'last week', created: at(24 * 5), updated: at(24 * 5), messages: 2 },
      { id: 'd', title: 'old', created: at(24 * 90), updated: at(24 * 90), messages: 2 },
    ], now);
    expect(groups.map((g) => g.label)).toEqual(['Today', 'Yesterday', 'Previous 7 days', 'Older']);
  });

  it('restores a saved answer with its sources, citations and diagram', () => {
    const m = fromStored({ role: 'assistant', content: 'Answer [S1].', created: 1,
                           meta: { model: 'm', elapsed_ms: 900, citations, diagram, stopped: true } });
    expect(m).toMatchObject({ role: 'assistant', model: 'm', elapsedMs: 900, diagram, stopped: true });
    expect(fromStored({ role: 'user', content: 'q', created: 1, meta: null })).toEqual({ role: 'user', content: 'q' });
  });
});

describe('Copy', () => {
  it('replaces the raw diagram block with a Mermaid block', async () => {
    const { copyText } = await import('./chat');
    const text = 'Sales come from orders [S1].\n```diagram\nNODE|src.orders|table\nNODE|dw.fact_sales|table\nEDGE|src.orders|dw.fact_sales|loads\n```\nDone.';
    const out = copyText({ content: text, diagram: null });
    expect(out).toContain('```mermaid\nflowchart LR');
    expect(out).not.toContain('NODE|');
    expect(out).toContain('Sales come from orders [S1].');
    expect(out.trim().endsWith('Done.')).toBe(true);
    expect(copyText({ content: 'No diagram here.', diagram: null })).toBe('No diagram here.');
  });
});
