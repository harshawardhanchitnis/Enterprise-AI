import { type ChatHandlers, fetchStatus, hasSession, signIn, signOut, streamChat, whenSignedOut } from './api';

/** A fetch response whose body arrives in the given chunks, as a slow network would deliver it. */
function streamed(chunks: string[]): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const c of chunks) controller.enqueue(encoder.encode(c));
      controller.close();
    },
  });
  return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
}

function handlers() {
  const seen: string[] = [];
  const h: ChatHandlers = {
    onRetrieval: (r) => seen.push(`retrieval:${(r as { passages: unknown[] }).passages.length}`),
    onToken: (t) => seen.push(`token:${t}`),
    onDone: () => seen.push('done'),
    onError: (m) => seen.push(`error:${m}`),
  } as ChatHandlers;
  return { h, seen };
}

const body = { query: 'q', history: [] };

describe('streamChat (Server-Sent Events over fetch)', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('reassembles events that are split across network chunks', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(streamed([
      'event: retrieval\ndata: {"passages": [1, 2]}\n\nevent: tok',
      'en\ndata: {"text": " Owners"}\n\n',
      'event: token\r\ndata: {"text": " are checked"}\r\n\r\nevent: done\ndata: {}\n\n',
    ])));
    const { h, seen } = handlers();
    await streamChat(body, h, new AbortController().signal);
    expect(seen).toEqual(['retrieval:2', 'token: Owners', 'token: are checked', 'done']);
  });

  it('reports a failed request with the server detail', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: 'query is empty' }), { status: 422 }),
    ));
    const { h, seen } = handlers();
    await streamChat(body, h, new AbortController().signal);
    expect(seen).toEqual(['error:Request failed: 422 (query is empty)']);
  });
});

describe('session handling', () => {
  afterEach(() => {
    signOut();
    vi.unstubAllGlobals();
  });

  it('keeps no token: the session is the HttpOnly cookie the API sets, and a 401 signs the app out', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ token: 'tok-1', user: { username: 'dev' } }), { status: 200 }))
      .mockResolvedValueOnce(new Response('expired', { status: 401 }));
    vi.stubGlobal('fetch', fetchMock);
    const signedOut = vi.fn();
    whenSignedOut(signedOut);

    await signIn('dev', 'not-a-real-password');
    expect(hasSession()).toBe(true);

    expect(localStorage.getItem('eai.session')).toBeNull();

    await expect(fetchStatus()).rejects.toThrow('401');
    expect(fetchMock.mock.calls[1][1].headers).toEqual({ 'X-EAI-Request': '1' });  // no Authorization header
    expect(hasSession()).toBe(false);
    expect(signedOut).toHaveBeenCalledOnce();
  });

  it('signing out asks the API to clear the cookie', () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    signOut();
    expect(fetchMock).toHaveBeenCalledWith('/api/auth/logout', { method: 'POST', headers: { 'X-EAI-Request': '1' } });
    expect(hasSession()).toBe(false);
  });

  it('turns a refused sign-in into a readable error', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Wrong username or password' }), { status: 401 }),
    ));
    await expect(signIn('dev', 'wrong')).rejects.toThrow('Wrong username or password');
    expect(hasSession()).toBe(false);
  });
});
