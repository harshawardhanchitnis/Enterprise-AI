// Typed client for the FastAPI gateway (framework-free, shared by every page). Streams Server-Sent Events over
// fetch, so a Stop button can abort the request (the server then cancels the model call or the agent run).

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
  support?: { status: 'unchecked' | 'supported' | 'unsupported' | 'source_backed'; problems: string[]; reviewed_by?: string };
}

/** Which systems a question searched, and whether the user chose them or the router guessed them. */
export interface Scope {
  systems: string[] | null;
  how: "chosen" | "guessed" | "all";
  reason?: string;
}

/** Why the evidence collector chose these assets; separate from whether an answer is supported. */
export interface EvidenceDiscovery {
  intent?: string;
  requested_count?: number | null;
  available_assets?: number;
  returned_assets?: number;
  selected_assets?: {
    symbol: string; source: string; layer: string; kind: string;
    evidence_ids?: string[]; dependency_count?: number; downstream_bi?: string[];
  }[];
  selection_basis?: string;
}

/** Observable answer coverage; neither this count nor a complete status establishes factual accuracy. */
export interface AnswerCoverage {
  status: 'complete' | 'partial' | 'not_applicable';
  requested?: number | null;
  available?: number;
  selected?: number;
  covered?: number;
  missing_assets?: string[];
}

export interface Status {
  index: { passages: number; by_layer: Record<string, number>; vectors: number; built_at: string | null };
  graph: { nodes: number; edges: number };
  retrieval: { modes: string[]; default_mode: string; embedder: string | null; reranker: string | null };
  llm: { provider: string; model: string };
  systems: Record<string, string[]>;
  memory?: { enabled: boolean };
  guard?: string | null;
  sandboxes?: string[];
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

/** What the guardrails did to one answer: refused it, removed lines from its sources, changed its text. */
export interface GuardReport {
  input: { check: string; detail: string }[];
  content: { check: string; detail: string; passage?: string }[];
  output: { check: string; detail: string }[];
}

export type AnswerMode = "auto" | "quick" | "explain";

/** A model the person may choose per question. Keys are never sent: only whether one is configured. */
export interface ModelChoice {
  id: string;
  label: string;
  provider: string;
  local: boolean;
  available: boolean;
  reason: string;
  reasoning: boolean;
}

/** A calculation answered in chat by the verified data service. */
export interface DataResult {
  status: string; system: string; sql: string; columns: string[]; rows: unknown[][]; truncated: boolean;
  untraced: number[]; checked_filters: string[]; how: string; seconds: number;
}

/** A diagram drawn in an answer (or from the graph), each edge checked against the knowledge graph. */
export interface DiagramNode {
  id: string;
  label: string;
  kind: string;
  node_id?: string | null;
  layer?: string | null;
}
export interface DiagramEdge {
  src: string;
  dst: string;
  label?: string;
  status?: "confirmed" | "unconfirmed";
}
export interface Diagram {
  nodes: DiagramNode[];
  edges: DiagramEdge[];
  origin?: "answer" | "graph";
  confirmed?: number;
  /** Set when the drawn diagram left out objects the question names and the graph's picture replaced it. */
  replaced?: string;
  /** Objects the question names that the diagram does not show (when no better picture was found). */
  missing?: string[];
}

/** One saved conversation in the history list, and a conversation with its messages. */
export interface HistoryItem {
  id: string;
  title: string;
  created: number;
  updated: number;
  messages: number;
}
export interface StoredMessage {
  role: "user" | "assistant";
  content: string;
  created: number;
  feedback?: "up" | "down" | null;
  meta: {
    model?: string; elapsed_ms?: number; citations?: Citations; diagram?: Diagram | null;
    architecture?: { system: string; target?: string } | null; guard?: GuardReport | null; memory?: MemoryUse | null;
    blocked?: boolean; stopped?: boolean; error?: string; passages?: PassageSummary[]; scope?: Scope; mode?: string;
    answer_mode?: AnswerMode | "data" | null; data?: DataResult; coverage?: AnswerCoverage; cached?: boolean;
  } | null;
}
export interface StoredConversation {
  id: string;
  title: string;
  created: number;
  updated: number;
  messages: StoredMessage[];
}

export interface ChatHandlers {
  onRetrieval: (data: {
    mode: string;
    rewritten: string;
    added_terms: string[];
    passages: PassageSummary[];
    scope: Scope;
    discovery?: EvidenceDiscovery;
    coverage?: AnswerCoverage;
  }) => void;
  onToken: (text: string) => void;
  /** The finished answer, shown at once; the source review then arrives with done. */
  onAnswer?: (data: {
    final_text: string; citations: Citations; diagram?: Diagram | null; coverage?: AnswerCoverage;
    model: string; answer_mode?: AnswerMode | "data" | null; reviewing?: boolean; elapsed_ms: number;
    data?: DataResult;
  }) => void;
  onDone: (data: {
    citations: Citations;
    model: string;
    prompt: string;
    elapsed_ms: number;
    final_text?: string;
    architecture?: { system: string; target?: string } | null;
    diagram?: Diagram | null;
    answer_mode?: AnswerMode | "data" | null;
    data?: DataResult;
    scope?: Scope;
    discovery?: EvidenceDiscovery;
    coverage?: AnswerCoverage;
    blocked?: boolean;
    guard?: GuardReport | null;
    conversation_id?: string | null;
    memory?: MemoryUse | null;
    cached?: boolean; // a saved answer to the same first question, given again without model calls
  }) => void;
  onError: (message: string) => void;
}

// ------------------------------------------------------------------------------------------- sessions

export interface User {
  username: string;
  display_name: string;
  roles: ("developer" | "data" | "approver")[];
}

// The session lives in an HttpOnly cookie set by the API, which page scripts (and so injected scripts) cannot
// read. The app only remembers, in memory, whether it is signed in. Tokens kept in localStorage by older
// versions are removed.
const OLD_SESSION = "eai.session";
try {
  localStorage.removeItem(OLD_SESSION);
} catch {
  /* storage unavailable */
}
let signedIn = false;
let onSignedOut: () => void = () => undefined;

/** Called when the API says the session is missing or expired, so the app can show the sign-in page. */
export function whenSignedOut(fn: () => void) {
  onSignedOut = fn;
}

/** Every request says it comes from the app: the API refuses cookie requests that change something without it. */
function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  return { ...extra, "X-EAI-Request": "1" };
}

function checkSession(res: Response) {
  if (res.status === 401 && signedIn) {
    signedIn = false;
    onSignedOut();
  }
}

export async function signIn(username: string, password: string): Promise<User> {
  const res = await fetch("/api/auth/login", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ username, password }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : `Sign-in failed (${res.status})`);
  signedIn = true;
  return body.user as User;
}

export async function signUp(username: string, password: string, displayName: string): Promise<User> {
  const res = await fetch("/api/auth/signup", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ username, password, display_name: displayName || null }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = body.detail;
    const message = typeof detail === "string" ? detail
      : Array.isArray(detail) && detail[0]?.msg ? `${detail[0].loc?.slice(-1)[0] ?? "Field"}: ${detail[0].msg}`
      : `Creating the account failed (${res.status})`;
    throw new Error(message);
  }
  signedIn = true;
  return body.user as User;
}

export function signOut() {
  signedIn = false;
  try {
    void Promise.resolve(fetch("/api/auth/logout", { method: "POST", headers: authHeaders() })).catch(() => undefined);
  } catch {
    /* offline: the cookie ends at its expiry time */
  }
}

/** Whether the app believes it is signed in (the cookie itself cannot be read). */
export const hasSession = () => signedIn;

/** Marks the session as live after the API confirmed the signed-in user (for example on page load). */
export function sessionConfirmed() {
  signedIn = true;
}

async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url, { headers: authHeaders() });
  checkSession(res);
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.json() as Promise<T>;
}

export const fetchAuthConfig = () =>
  getJson<{ required: boolean; roles: string[]; allow_signup?: boolean; signup_roles?: string[] }>("/api/auth/config");
export const fetchMe = () => getJson<{ required: boolean; user: User | null }>("/api/auth/me");

export const fetchStatus = () => getJson<Status>("/api/status");

/** Files changed, added or removed in each system since the index was built. */
export interface Freshness {
  built_at: string | null;
  known: boolean;
  stale: boolean;
  systems: { system: string; changed: number; added: number; removed: number; files: string[] }[];
}

export const fetchFreshness = () => getJson<Freshness>("/api/index/freshness");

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
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(body),
    signal,
  });
  checkSession(res);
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
    conversation_id?: string;
    model?: string;
    answer_mode?: AnswerMode;
    think?: boolean;
    top_k?: number;
  },
  handlers: ChatHandlers,
  signal: AbortSignal,
): Promise<void> {
  await postEvents("/api/chat", body, (event, payload) => {
    if (event === "retrieval") handlers.onRetrieval(payload);
    else if (event === "token") handlers.onToken(payload.text);
    else if (event === "answer") handlers.onAnswer?.(payload);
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
  guarded?: { check: string; detail: string }[]; // lines the content guard removed from this result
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
  status: "open";
  affected: string[];
  evidence: string[];
  approved_by: string;
  approval_hash: string;
  created_at: string;
  change?: ChangePlan | null;
  applied?: ChangeResult | null;
}

/** A patch made by code (a column rename): part of what the approver approves, applied to a sandbox copy. */
export interface ChangePlan {
  kind: string;
  system: string;
  table: string;
  column: string;
  new_name: string;
  files: { source: string; path: string; kind: string; added: number; removed: number; diff: string }[];
  manual: { name: string; kind: string; path: string; why: string }[];
  note?: string;
}

/** The approved patch applied to a sandbox copy of the sources, and the checks run on the result. */
export interface ChangeResult {
  ok: boolean;
  where: string;
  branch: string | null;
  commits: Record<string, string>;
  files_changed: number;
  change: string;
  checks: { name: string; status: 'passed' | 'failed' | 'skipped'; detail: string }[];
}

export interface Rejection {
  rejected: true;
  request_id: string;
  reason: string;
}

/** What the Action agent wants to write: the run waits until a person approves, edits or rejects it. */
export interface ActionRequest {
  id: string;
  thread_id: string;
  tool: string;
  payload: TicketPayload;
  payload_hash: string;
  status: "pending" | "approved" | "rejected" | "applied";
  requested_by: string | null;
  approved_by: string | null;
  approved_hash: string | null;
  reason: string | null;
  result: Ticket | null;
  created_at: string;
  updated_at: string;
  history?: { at: string; event: string; actor: string | null; [detail: string]: unknown }[];
}

export interface TicketPayload {
  title: string;
  summary: string;
  priority: "low" | "medium" | "high";
  affected: string[];
  evidence: string[];
  change?: ChangePlan | null;
}

/** Thumbs up or down (or null to clear) on the turn-th answer of a conversation; turn 1 is the first answer. */
export const rateAnswer = (body: {
  conversation_id: string; turn: number; rating: "up" | "down" | null; question: string; answer: string;
  comment?: string; model?: string; systems?: string[];
}) => postJson<{ rating: "up" | "down" | null }>("/api/feedback", body);

async function postJson<T>(url: string, body: unknown): Promise<T> {
  const res = await fetch(url, { method: "POST", headers: authHeaders({ "Content-Type": "application/json" }), body: JSON.stringify(body) });
  checkSession(res);
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      const err = await res.json();
      detail = typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail ?? err);
    } catch {
      /* not JSON */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const fetchApproval = (id: string) => getJson<ActionRequest>(`/api/approvals/${encodeURIComponent(id)}`);
/** Change requests this person may see: every one for an approver, otherwise those their own runs made. */
export const fetchApprovals = (status?: ActionRequest["status"]) =>
  getJson<{ requests: ActionRequest[] }>(`/api/approvals${status ? `?status=${status}` : ""}`);
export const approveRequest = (id: string, by: string) =>
  postJson<ActionRequest>(`/api/approvals/${encodeURIComponent(id)}/approve`, { by });
export const editRequest = (id: string, payload: Partial<TicketPayload>, by: string) =>
  postJson<ActionRequest>(`/api/approvals/${encodeURIComponent(id)}/edit`, { payload, by });
export const rejectRequest = (id: string, reason: string, by: string) =>
  postJson<ActionRequest>(`/api/approvals/${encodeURIComponent(id)}/reject`, { reason, by });

export interface AgentAnswer {
  text: string;
  verified: boolean;
  removed_statements?: number;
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
  ticket: Ticket | Rejection | { error: unknown } | null;
  approval: { request_id: string; status: ActionRequest["status"] } | null;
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
  approval: AgentAnswer["approval"];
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

// ------------------------------------------------------------------------------------------- memory

/** What memory added to one answer (the done event). */
export interface MemoryUse {
  summary: boolean;
  turns: number;
  profile: boolean;
  glossary: string[];
  lessons: number;
  search_terms: string[];
}

export interface Profile {
  default_system?: string | null;
  answer_style?: "brief" | "detailed" | null;
  notes?: string[];
  updated_at?: string;
}

export interface ConversationRef {
  id: string;
  title: string | null;
  turns: number;
  updated_at: string;
}

export interface MemoryEntry {
  key: string;
  term?: string;
  meaning?: string;
  text?: string;
  status: "proposed" | "approved";
  proposed_by: string;
  approved_by: string | null;
  at: string;
}

export interface MemoryView {
  user: string;
  profile: Profile;
  conversations: ConversationRef[];
  my_proposals: MemoryEntry[];
  retention_days: number;
  window_turns: number;
}

async function sendJson<T>(method: string, url: string, body?: unknown): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: authHeaders(body === undefined ? {} : { "Content-Type": "application/json" }),
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  checkSession(res);
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      const err = await res.json();
      detail = typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail ?? err);
    } catch {
      /* not JSON */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export type MemoryKind = "glossary" | "lessons";
export const fetchMemory = () => getJson<MemoryView>("/api/memory");
export const saveProfile = (p: Profile) => sendJson<Profile>("PUT", "/api/memory/profile", p);
export const deleteConversation = (id: string) =>
  sendJson<{ deleted: string }>("DELETE", `/api/memory/conversations/${encodeURIComponent(id)}`);

export const fetchFlow = (system: string, sources = true) =>
  getJson<Diagram & { truncated?: boolean; total?: number }>(
    addQuery("/api/graph/flow", { system, sources: sources ? "true" : "false" }));

export const fetchModels = () => getJson<{ default: string; models: ModelChoice[] }>("/api/models");

// Chat history: the conversation list in the sidebar.
export const fetchHistory = (q = "") =>
  getJson<{ conversations: HistoryItem[] }>(addQuery("/api/history", { q })).then((r) => r.conversations);
export const fetchChat = (id: string) => getJson<StoredConversation>(`/api/history/${encodeURIComponent(id)}`);
export const renameChat = (id: string, title: string) =>
  sendJson<{ id: string; title: string }>("PATCH", `/api/history/${encodeURIComponent(id)}`, { title });
export const deleteChat = (id: string) =>
  sendJson<{ deleted: string }>("DELETE", `/api/history/${encodeURIComponent(id)}`);
export const forgetMe = () =>
  sendJson<{ forgotten: string; removed: Record<string, number>; kept: string }>("POST", "/api/memory/forget", { confirm: "forget me" });
export const fetchEntries = (kind: MemoryKind) =>
  getJson<Record<MemoryKind, MemoryEntry[]>>(`/api/memory/${kind}`).then((r) => r[kind]);
export const proposeEntry = (kind: MemoryKind, body: { term?: string; meaning?: string; text?: string }) =>
  sendJson<MemoryEntry>("POST", `/api/memory/${kind}`, body);
export const decideEntry = (kind: MemoryKind, key: string, approve: boolean) =>
  sendJson<MemoryEntry | { key: string; status: "rejected" }>("POST", `/api/memory/${kind}/${encodeURIComponent(key)}/decide`, { approve });

// ---------------------------------------------------------------- Phase 4: map explorer, data answers, workspaces
export interface MapNode {
  id: string;
  kind: string;
  layer: Layer;
  name: string;
  path: string | null;
  source: string | null;
  passage_id?: string | null;
  evidence_id?: string | null;
  evidence_kind?: "definition" | "reference";
}
export interface MapEdge {
  src: string;
  dst: string;
  type: string;
  confidence: string;
  evidence?: string | null;
}
export interface Neighbourhood {
  center: MapNode | null;
  nodes: MapNode[];
  edges: MapEdge[];
  truncated: boolean;
}
export interface EstateMap extends Neighbourhood {
  total: number;
  groups: Record<string, Record<string, number>>;
  group_by: "system" | "workspace";
  group_labels: Record<string, string>;
  group_nodes: Record<string, string[]>;
  workspaces: { id: string; name: string }[];
}
export const fetchEstateMap = (system: string, kind: string, groupBy = "system", workspace = "") =>
  getJson<EstateMap>(addQuery("/api/graph/estate", { system, kind, group_by: groupBy, workspace }));
export const fetchTrace = (id: string, direction: "upstream" | "downstream", system = '') =>
  getJson<Neighbourhood>(addQuery("/api/graph/trace", { id, direction, system }));
export const fetchPassage = (id: string) =>
  getJson<{ id: string; node_id: string | null; source: string; path: string; start_line: number; end_line: number; text: string }>(
    addQuery("/api/passage", { id }),
  );

function addQuery(path: string, entries: Record<string, string>) {
  const params = new URLSearchParams(Object.entries(entries).filter(([, value]) => value));
  return params.size ? path + "?" + params.toString() : path;
}
export const fetchNeighbourhood = (id: string, depth = 1, layers?: string[]) =>
  getJson<Neighbourhood>(
    `/api/graph/neighbourhood?id=${encodeURIComponent(id)}&depth=${depth}` + (layers?.length ? `&layers=${layers.join(",")}` : ""),
  );
export const fetchImpactWith = (id: string, lineage: boolean, depth = 8) =>
  getJson<{ node: string; impacted: ImpactItem[] }>(
    `/api/graph/impact?id=${encodeURIComponent(id)}&depth=${depth}&lineage=${lineage}`,
  );
export interface ColumnImpact {
  changes: { column: string; evidence: string | null; items: {
    id: string; name: string; kind: string; confidence: "possible" | "verified";
    file: string | null; line: number | null; evidence: string | null;
  }[] }[];
  messages: string[];
}
export const checkColumnImpact = (proposal: string) =>
  sendJson<ColumnImpact>("POST", "/api/graph/column-impact", { proposal });
export const fetchDependencies = (id: string, depth = 8) =>
  getJson<{ node: string; dependencies: ImpactItem[] }>(`/api/graph/dependencies?id=${encodeURIComponent(id)}&depth=${depth}`);

interface ReviewSource { file: string | null; line: number | null; evidence: string | null }
export interface ModelReview {
  model: string;
  findings: (ReviewSource & { rule: string; object: string; message: string })[];
  relationships: (ReviewSource & { from: string; to: string; cardinality: string; filter: string; active: boolean })[];
  snapshots: (ReviewSource & { table: string; status: string; export?: string; reason?: string })[];
}
export const fetchModelReview = (model: string) =>
  getJson<ModelReview>(addQuery("/api/powerbi/model-review", { model }));

export interface DataAnswer {
  question: string;
  system: string;
  status: "verified" | "not_verified" | "unanswerable" | "error";
  checked_filters?: string[];
  text: string;
  sql: string;
  columns: string[];
  rows: unknown[][];
  truncated: boolean;
  untraced: number[];
  attempts: { sql: string; ok: boolean; code?: string; error?: string; rows?: number }[];
  schema_tables: string[];
  calls: { purpose: string; ms: number; served_by: string | null; cost_reported: number | null }[];
  seconds: number;
  how: string;
  metric?: { id: string; title: string; unit: string; description: string; source: string } | null;
}
export const askData = (question: string, system?: string, metric?: string, start?: string, end?: string) =>
  postJson<DataAnswer>("/api/data/ask", { question, system: system || undefined, metric: metric || undefined,
    period_start: start || undefined, period_end: end || undefined });

export interface BusinessMetric {
  id: string;
  system: string;
  title: string;
  description: string;
  unit: string;
}
export interface ReportImpact {
  reports: MapNode[];
  truncated: boolean;
  unresolved_assets: string[];
  available: boolean;
}
export interface OperationalNote {
  id: string; kind: string; title: string; description: string; document: string; assets: string[];
}
export interface QualityReport {
  system: string;
  checked_at: string;
  knowledge: OperationalNote[];
  checks: { id: string; title: string; description: string; expected: number; actual?: number;
    status: "passed" | "failed" | "error"; error?: string; source: string; assets: string[];
    checked_at: string; impact: ReportImpact; knowledge: OperationalNote[] }[];
  freshness: { id: string; title: string; job: string; status: "fresh" | "stale" | "unknown"; as_of: string;
    last_success: string | null; age_hours: number | null; max_age_hours: number; sample: boolean; assets: string[];
    checked_at: string; impact: ReportImpact; knowledge: OperationalNote[] }[];
  runs: { job: string; status: "succeeded" | "failed" | "cancelled"; finished_at: string; detail: string; sample: boolean }[];
}
export const fetchMetrics = () => getJson<{ metrics: BusinessMetric[] }>("/api/data/metrics");
export const fetchQuality = (system: string) => getJson<QualityReport>(addQuery("/api/data/quality", { system }));

export interface SpringRow {
  endpoint: string;
  id: string;
  handler: string[];
  calls: string[];
  repositories: string[];
  entities: string[];
  tables: string[];
}
export interface ApiRow {
  operation: string;
  operation_id: string | null;
  api: string | null;
  schemas: string[];
  code_endpoints: string[];
  id: string;
}
export interface AiInventory {
  prompts: { id: string; version: number; file: string; role: string; constraints: number; examples: number }[];
  models: { provider: string; chain: string[]; temperature: number; max_tokens: number; free_only: boolean;
            active?: string; review?: string | null };
  agents: { agent: string; tools: string[]; writes: string[] }[];
  mcp_servers: string[];
}
export interface BiModel {
  model: string;
  id: string;
  tables: { table: string; id: string; reads: string[]; columns: number }[];
  measures: { measure: string; table: string; id: string; dax: string; uses: string[] }[];
  visuals: { visual: string; id: string; fields: string[] }[];
}
export interface SchemaObject {
  name: string;
  id: string;
  kind: string;
  source: string;
  columns: string[];
  sample_rows: number | null;
  used_by: number;
}
export const fetchSpringMap = () => getJson<{ rows: SpringRow[] }>("/api/workspace/spring-map");
export const fetchApiMap = () => getJson<{ rows: ApiRow[] }>("/api/workspace/api-map");
export const fetchAiInventory = () => getJson<AiInventory>("/api/workspace/ai-inventory");
export const fetchBiModels = () => getJson<{ models: BiModel[] }>("/api/workspace/bi-models");
export const fetchSchema = (system: string) =>
  getJson<{ system: string; sample_database: boolean; objects: SchemaObject[] }>(
    `/api/workspace/schema?system=${encodeURIComponent(system)}`,
  );
