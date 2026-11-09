// Typed client for the FastAPI gateway. Streams /api/chat Server-Sent Events over fetch,
// so the Stop button can abort the request (the server then cancels the model call).

export type Layer = "code" | "api" | "data" | "etl" | "bi" | "doc" | "ai";

export interface PassageSummary {
  handle: string;
  id: string;
  source: string;
  path: string;
  layer: Layer;
  kind: string;
  symbol: string;
  start_line: number;
  end_line: number;
  commit: string | null;
  commit_date: string | null;
  score: number;
  ranks: Record<string, number>;
  excerpt: string;
}

export interface Citations {
  cited: { handle: string; passage_id: string; symbol: string; path: string; start_line: number; end_line: number }[];
  unknown: string[];
  claims: number;
  cited_claims: number;
  coverage: number;
  valid: boolean;
}

/** Which systems a question searched, and whether the user chose them or the router guessed them. */
export interface Scope {
  systems: string[] | null;
  how: "chosen" | "guessed" | "all";
  reason?: string;
}

export interface Status {
  index: { passages: number; by_layer: Record<string, number>; vectors: number; built_at: string | null };
  graph: { nodes: number; edges: number };
  retrieval: { modes: string[]; default_mode: string; embedder: string | null; reranker: string | null };
  llm: { provider: string; model: string };
  systems: Record<string, string[]>;
}

export interface GraphNodeRef {
  id: string;
  kind: string;
  layer: Layer;
  name: string;
  path: string | null;
  passage_id: string | null;
}

export interface ImpactItem extends GraphNodeRef {
  depth: number;
  confidence: "verified" | "possible";
  effect: "schema" | "data";
  via: { src: string; dst: string; type: string; evidence: string | null; confidence: string }[];
}

export interface ChatHandlers {
  onRetrieval: (data: {
    mode: string;
    rewritten: string;
    added_terms: string[];
    passages: PassageSummary[];
    scope: Scope;
  }) => void;
  onToken: (text: string) => void;
  onDone: (data: { citations: Citations; model: string; prompt: string; elapsed_ms: number }) => void;
  onError: (message: string) => void;
}

async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.json() as Promise<T>;
}

export const fetchStatus = () => getJson<Status>("/api/status");

export const searchNodes = (q: string) =>
  getJson<{ nodes: GraphNodeRef[] }>(`/api/graph/search?q=${encodeURIComponent(q)}&limit=12`);

export const fetchImpact = (id: string, depth = 8) =>
  getJson<{ node: string; impacted: ImpactItem[] }>(`/api/graph/impact?id=${encodeURIComponent(id)}&depth=${depth}`);

export async function streamChat(
  body: {
    query: string;
    history: { role: string; content: string }[];
    mode?: string;
    systems?: string[];
    auto_scope?: boolean;
  },
  handlers: ChatHandlers,
  signal: AbortSignal,
): Promise<void> {
  const res = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok || !res.body) {
    handlers.onError(`Request failed: ${res.status}`);
    return;
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const blocks = buffer.split(/\r?\n\r?\n/);
    buffer = blocks.pop() ?? "";
    for (const block of blocks) {
      let event = "message";
      const data: string[] = [];
      for (const line of block.split(/\r?\n/)) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trim());
      }
      if (!data.length) continue;
      const payload = JSON.parse(data.join("\n"));
      if (event === "retrieval") handlers.onRetrieval(payload);
      else if (event === "token") handlers.onToken(payload.text);
      else if (event === "done") handlers.onDone(payload);
      else if (event === "error") handlers.onError(payload.message);
    }
  }
}
