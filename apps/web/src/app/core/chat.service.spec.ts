import { ChatService } from './chat.service';
import type { AnswerCoverage, Citations, EvidenceDiscovery } from './api';

function stream(events: [string, unknown][]): Response {
  const encoder = new TextEncoder();
  return new Response(new ReadableStream({
    start(controller) {
      for (const [name, value] of events) {
        controller.enqueue(encoder.encode(`event: ${name}\ndata: ${JSON.stringify(value)}\n\n`));
      }
      controller.close();
    },
  }), { status: 200 });
}

const discovery: EvidenceDiscovery = {
  intent: 'table_inventory', requested_count: 10, available_assets: 12, returned_assets: 10,
  selected_assets: [{ symbol: 'dw.shipments', source: 'dispatch', kind: 'table', layer: 'data' }],
  selection_basis: 'Tables selected by their documented dependencies and reporting use.',
};
const partial: AnswerCoverage = { status: 'partial', requested: 10, selected: 10, covered: 8, missing_assets: ['dw.depot', 'dw.calendar'] };
const citations: Citations = {
  cited: [], unknown: [], claims: 1, cited_claims: 0, coverage: 0, valid: true,
  support: { status: 'unsupported', problems: ['A cited excerpt does not show the claimed row count.'] },
};

describe('ChatService evidence metadata', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('keeps retrieved asset selection and final incomplete coverage alongside citation review', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(stream([
      ['retrieval', { passages: [], mode: 'hybrid', scope: { systems: ['dispatch'], how: 'chosen' }, discovery }],
      ['token', { text: 'A draft.' }],
      ['done', { final_text: 'The corrected answer.', model: 'local', elapsed_ms: 25, coverage: partial, citations }],
    ])));
    const chat = new ChatService();
    await chat.send('List ten tables.', 'hybrid');
    const answer = chat.messages()[1];
    expect(answer.content).toBe('The corrected answer.');
    expect(answer.discovery).toEqual(discovery);
    expect(answer.coverage).toEqual(partial);
    expect(answer.citations?.support?.status).toBe('unsupported');
    expect(answer.scope?.systems).toEqual(['dispatch']);
    expect(chat.busy()).toBe(false);
  });

  it('accepts a revised coverage count and a focused diagram in the final event', async () => {
    const complete: AnswerCoverage = { ...partial, status: 'complete', covered: 10, missing_assets: [] };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(stream([
      ['retrieval', { passages: [], mode: 'hybrid', scope: { systems: ['dispatch'], how: 'chosen' }, coverage: partial }],
      ['done', { final_text: 'All selected tables are included.', model: 'local', elapsed_ms: 25, coverage: complete,
        discovery, architecture: { system: 'dispatch', target: 'data:table:dispatch.dw.shipments' }, citations }],
    ])));
    const chat = new ChatService();
    await chat.send('Explain the shipment pipeline.', 'hybrid');
    expect(chat.messages()[1].coverage).toEqual(complete);
    expect(chat.messages()[1].architecture).toEqual({ system: 'dispatch', target: 'data:table:dispatch.dw.shipments' });
    expect(chat.messages()[1].citations).toEqual(citations);
  });
});
