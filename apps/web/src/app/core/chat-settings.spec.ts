import { ChatService } from './chat.service';

function stream(events: [string, unknown][]): Response {
  const encoder = new TextEncoder();
  return new Response(new ReadableStream({
    start(controller) {
      for (const [name, value] of events) controller.enqueue(encoder.encode(`event: ${name}\ndata: ${JSON.stringify(value)}\n\n`));
      controller.close();
    },
  }), { status: 200 });
}

const citations = { cited: [], unknown: [], claims: 1, cited_claims: 1, coverage: 1, valid: true };

describe('ChatService answer settings', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => vi.unstubAllGlobals());

  it('sends the chosen model, length, reasoning and source count with the question', async () => {
    const fetchMock = vi.fn().mockResolvedValue(stream([['done', { final_text: 'Done.', citations }]]));
    vi.stubGlobal('fetch', fetchMock);
    const chat = new ChatService();
    chat.setSettings({ model: 'ollama:qwen3.5:9b', answerMode: 'quick', think: true, topK: 6 });
    await chat.send('What is the grain of bi.v_sales?', 'hybrid');
    const body = JSON.parse(fetchMock.mock.calls[0][1].body);
    expect(body).toMatchObject({ model: 'ollama:qwen3.5:9b', answer_mode: 'quick', think: true, top_k: 6 });
    expect(JSON.parse(localStorage.getItem('eai.chat.settings')!).model).toBe('ollama:qwen3.5:9b');
  });

  it('falls back to the default model when the saved one is no longer available', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ default: 'default', models: [
      { id: 'default', label: 'Default', provider: 'ollama', local: true, available: true, reason: '', reasoning: true },
      { id: 'gemini:gemini-3.5-flash-lite', label: 'Gemini', provider: 'gemini', local: false, available: false,
        reason: 'GEMINI_API_KEY is not set', reasoning: false },
    ] }), { status: 200 })));
    const chat = new ChatService();
    chat.setSettings({ model: 'gemini:gemini-3.5-flash-lite' });
    await chat.loadModels();
    expect(chat.models().length).toBe(2);
    expect(chat.settings().model).toBe('default');
  });

  it('shows the answer before the source review and marks a corrected one', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(stream([
      ['token', { text: 'Draft with 999 rows.' }],
      ['answer', { final_text: 'Draft with 999 rows.', citations, answer_mode: 'quick', reviewing: true, model: 'local' }],
      ['done', { final_text: 'Corrected without the row count.', citations, answer_mode: 'quick', model: 'local' }],
    ])));
    const chat = new ChatService();
    await chat.send('How big is the table?', 'hybrid');
    const answer = chat.messages()[1];
    expect(answer.content).toBe('Corrected without the row count.');
    expect(answer.corrected).toBe(true);
    expect(answer.reviewing).toBe(false);
    expect(answer.answerMode).toBe('quick');
    expect(answer.question).toBe('How big is the table?');
  });
});
