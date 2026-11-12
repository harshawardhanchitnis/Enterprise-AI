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

/**
 * POST a JSON body and read the Server-Sent Events it streams back, one callback per event.
 * EventSource only does GET, so the stream is read from fetch; aborting the signal closes it, and the
 * server then cancels the work (for an agent run, everything up to the last finished node is kept).
 */
async function postEvents(
  url: string,
  body: unknown,
  onEvent: (event: string, data: any) => void,
  signal: AbortSignal,
): Promise<void> {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok || !res.body) {
    let detail = "";
    try {
      const err = await res.json();
      detail = typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail ?? err);
    } catch {
      /* not JSON */
    }
    onEvent("error", { message: `Request failed: ${res.status}${detail ? ` (${detail})` : ""}` });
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
      if (data.length) onEvent(event, JSON.parse(data.join("\n")));
    }
  }
}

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
  await postEvents("/api/chat", body, (event, payload) => {
    if (event === "retrieval") handlers.onRetrieval(payload);
    else if (event === "token") handlers.onToken(payload.text);
    else if (event === "done") handlers.onDone(payload);
    else if (event === "error") handlers.onError(payload.message);
  }, signal);
}

// ------------------------------------------------------------------------------------------- agent team

export type AgentRole = "code_analyst" | "data_analyst" | "impact_analyst";

export interface PlanStep {
  id: string;
  agent: AgentRole;
  goal: string;
  status: "pending" | "done" | "dropped";
}

export interface ToolEvent {
  step: string;
  agent: string;
  tool: string;
  args: Record<string, unknown>;
  ok: boolean;
  summary: string;
  cites: string[];
  ms: number;
}

export interface Finding {
  step: string;
  agent: string;
  goal?: string;
  text: string;
  cites: string[];
  how: string;
}

/** The graph and the database disagreed; the supervisor replans to resolve it. */
export interface Contradiction {
  kind: "missing_in_db" | "missing_in_graph" | "not_in_sandbox";
  subject: string;
  step: string;
  graph: string;
  sandbox: string;
  system?: string;
  cites?: string[];
}

export interface Evidence {
  handle: string;
  id: string;
  source: string;
  path: string;
  layer: Layer;
  kind: string;
  symbol: string;
  start_line: number;
  end_line: number;
  text: string;
}

export interface Ticket {
  id: string;
  title: string;
  summary: string;
  priority: "low" | "medium" | "high";
  status: "draft" | "approved" | "rejected";
  affected: string[];
  evidence: string[];
  created_at: string;
}

export interface AgentAnswer {
  text: string;
  verified: boolean;
  problems: string[];
  checked_by: string[];
  citations: Citations;
  evidence: Evidence[];
  evidence_found: number;
  contradictions: Contradiction[];
  replans: number;
  plan: PlanStep[];
  plan_source: string;
  tool_calls: number;
  ticket: Ticket | { error: unknown } | null;
  llm: {
    model_calls: number;
    calls_with_reported_cost: number;
    reported_cost_total: number | null;
    calls_without_cost_information: number;
    served_by: string[];
  };
}

export interface AgentRunState {
  question: string;
  systems: string[] | null;
  plan: PlanStep[];
  plan_source: string;
  findings: Finding[];
  contradictions: Contradiction[];
  replans: number;
  trace: Record<string, unknown>[];
  tool_events: ToolEvent[];
  answer: AgentAnswer | null;
  ticket: AgentAnswer["ticket"];
  next: string[];
  thread_id: string;
}

export const streamAgent = (
  body: { question: string; systems?: string[]; allow_actions?: boolean; thread_id?: string },
  onEvent: (event: string, data: any) => void,
  signal: AbortSignal,
) => postEvents("/api/agent", body, onEvent, signal);

export const resumeAgent = (threadId: string, onEvent: (event: string, data: any) => void, signal: AbortSignal) =>
  postEvents("/api/agent/resume", { thread_id: threadId }, onEvent, signal);

export const fetchAgentState = (threadId: string) =>
  getJson<AgentRunState>(`/api/agent/state?thread_id=${encodeURIComponent(threadId)}`);
