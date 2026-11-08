import { useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import {
  type Citations,
  type GraphNodeRef,
  type ImpactItem,
  type PassageSummary,
  type Scope,
  type Status,
  fetchImpact,
  fetchStatus,
  searchNodes,
  streamChat,
} from "./api";

interface Message {
  role: "user" | "assistant";
  content: string;
  passages?: PassageSummary[];
  citations?: Citations;
  mode?: string;
  addedTerms?: string[];
  scope?: Scope;
  model?: string;
  elapsedMs?: number;
  streaming?: boolean;
  stopped?: boolean;
  error?: string;
}

const MODES = ["hybrid_rerank", "hybrid", "vector", "bm25"];
const EXAMPLES = [
  "Where is a new owner saved?",
  "Which view gives the front desk the owners' phone numbers?",
  "How is a new pet validated before it is saved?",
  "Which Java entity maps to the visits table?",
];

export default function App() {
  const [tab, setTab] = useState<"chat" | "impact">("chat");
  const [status, setStatus] = useState<Status | null>(null);
  const [statusError, setStatusError] = useState(false);

  useEffect(() => {
    fetchStatus().then(setStatus).catch(() => setStatusError(true));
  }, []);

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo" aria-hidden>◆</span>
          <span>Enterprise AI Assistant</span>
        </div>
        <nav className="tabs" role="tablist">
          <button role="tab" aria-selected={tab === "chat"} className={tab === "chat" ? "on" : ""} onClick={() => setTab("chat")}>
            Ask
          </button>
          <button role="tab" aria-selected={tab === "impact"} className={tab === "impact" ? "on" : ""} onClick={() => setTab("impact")}>
            Impact explorer
          </button>
        </nav>
        <div className="status">
          {status ? (
            <>
              <span className="pill">{status.index.passages} passages</span>
              <span className="pill">{status.graph.nodes} graph nodes</span>
              <span className="pill" title={status.llm.provider}>{status.llm.model}</span>
            </>
          ) : (
            <span className="pill warn">{statusError ? "API not reachable" : "Connecting…"}</span>
          )}
        </div>
      </header>
      {tab === "chat" ? (
        <ChatView
          defaultMode={status?.retrieval.default_mode ?? "hybrid_rerank"}
          systems={Object.keys(status?.systems ?? {})}
        />
      ) : (
        <ImpactView />
      )}
    </div>
  );
}

function ChatView({ defaultMode, systems }: { defaultMode: string; systems: string[] }) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [mode, setMode] = useState(defaultMode);
  const [system, setSystem] = useState(""); // "" = every system, "auto" = let the router guess
  const [selected, setSelected] = useState<number | null>(null);
  const [highlight, setHighlight] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);
  const busy = messages.some((m) => m.streaming);

  useEffect(() => {
    setMode(defaultMode);
  }, [defaultMode]);
  useEffect(() => {
    // Block body: newer browsers return a Promise from scrollIntoView, which React must not receive.
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const update = (idx: number, patch: Partial<Message> | ((m: Message) => Partial<Message>)) =>
    setMessages((prev) => prev.map((m, i) => (i === idx ? { ...m, ...(typeof patch === "function" ? patch(m) : patch) } : m)));

  async function send(question: string) {
    const q = question.trim();
    if (!q || busy) return;
    const history = messages.filter((m) => !m.streaming && !m.error).map((m) => ({ role: m.role, content: m.content }));
    const idx = messages.length + 1;
    setMessages((prev) => [...prev, { role: "user", content: q }, { role: "assistant", content: "", streaming: true }]);
    setSelected(idx);
    setInput("");
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      await streamChat(
        {
          query: q,
          history,
          mode,
          systems: system && system !== "auto" ? [system] : undefined,
          auto_scope: system === "auto",
        },
        {
          onRetrieval: (d) =>
            update(idx, { passages: d.passages, mode: d.mode, addedTerms: d.added_terms, scope: d.scope }),
          onToken: (t) => update(idx, (m) => ({ content: m.content + t })),
          onDone: (d) => update(idx, { citations: d.citations, model: d.model, elapsedMs: d.elapsed_ms, streaming: false }),
          onError: (e) => update(idx, { error: e, streaming: false }),
        },
        controller.signal,
      );
      update(idx, (m) => (m.streaming ? { streaming: false } : {}));
    } catch (err) {
      if ((err as Error).name === "AbortError") update(idx, { streaming: false, stopped: true });
      else update(idx, { streaming: false, error: String(err) });
    }
  }

  const current = selected !== null ? messages[selected] : undefined;

  return (
    <main className="chat-layout">
      <section className="chat">
        <div className="messages">
          {messages.length === 0 && (
            <div className="empty">
              <h1>Ask about the code, the data and how they connect</h1>
              <p>Every answer cites the passages it used. Try one of these:</p>
              <div className="examples">
                {EXAMPLES.map((e) => (
                  <button key={e} onClick={() => send(e)}>{e}</button>
                ))}
              </div>
            </div>
          )}
          {messages.map((m, i) =>
            m.role === "user" ? (
              <div key={i} className="msg user">{m.content}</div>
            ) : (
              <div key={i} className={`msg assistant ${selected === i ? "selected" : ""}`} onClick={() => setSelected(i)}>
                <Answer text={m.content} onCite={(h) => { setSelected(i); setHighlight(h); }} />
                {m.streaming && <span className="cursor" aria-label="Generating" />}
                {m.stopped && <p className="note">Stopped.</p>}
                {m.error && <p className="note error">{m.error}</p>}
                {!m.streaming && m.citations && (
                  <p className="meta">
                    {m.model} · {((m.elapsedMs ?? 0) / 1000).toFixed(1)} s · {m.citations.cited.length} cited
                    {m.citations.unknown.length > 0 && <span className="bad"> · unknown {m.citations.unknown.join(", ")}</span>}
                  </p>
                )}
              </div>
            ),
          )}
          <div ref={endRef} />
        </div>
        <form className="composer" onSubmit={(e) => { e.preventDefault(); send(input); }}>
          <textarea
            value={input}
            placeholder="Ask a question about the codebase, the database or the reports…"
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input); } }}
            rows={2}
          />
          <div className="composer-row">
            <div className="composer-options">
            {systems.length > 1 && (
              <label>
                Search in
                <select value={system} onChange={(e) => setSystem(e.target.value)}>
                  <option value="">All systems</option>
                  <option value="auto">Auto (guess from the question)</option>
                  {systems.map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
              </label>
            )}
            <label>
              Retrieval
              <select value={mode} onChange={(e) => setMode(e.target.value)}>
                {MODES.map((m) => <option key={m} value={m}>{m}</option>)}
              </select>
            </label>
            </div>
            {busy ? (
              <button type="button" className="stop" onClick={() => abortRef.current?.abort()}>Stop</button>
            ) : (
              <button type="submit" disabled={!input.trim()}>Ask</button>
            )}
          </div>
        </form>
      </section>
      <aside className="sources" aria-label="Sources">
        <SourcesPanel message={current} highlight={highlight} />
      </aside>
    </main>
  );
}

function Answer({ text, onCite }: { text: string; onCite: (handle: string) => void }) {
  const linked = useMemo(() => text.replace(/\[S(\d+)\]/g, "[S$1](#cite-S$1)"), [text]);
  return (
    <div className="answer">
      <ReactMarkdown
        components={{
          a: ({ href, children }) =>
            href?.startsWith("#cite-") ? (
              <button className="cite" onClick={(e) => { e.stopPropagation(); onCite(href.slice(6)); }}>{children}</button>
            ) : (
              <a href={href} target="_blank" rel="noreferrer">{children}</a>
            ),
        }}
      >
        {linked}
      </ReactMarkdown>
    </div>
  );
}

function SourcesPanel({ message, highlight }: { message?: Message; highlight: string | null }) {
  const refs = useRef<Record<string, HTMLDivElement | null>>({});
  useEffect(() => {
    if (highlight) refs.current[highlight]?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [highlight]);

  if (!message?.passages) {
    return <p className="hint">Sources for the selected answer appear here, each with its passage ID, file and lines.</p>;
  }
  const cited = new Set(message.citations?.cited.map((c) => c.handle));
  return (
    <>
      <div className="sources-head">
        <h2>{message.passages.length} sources</h2>
        <span className="pill">{message.mode}</span>
      </div>
      {message.scope && (
        <p className="hint" title={message.scope.reason}>
          Searched {message.scope.systems ? message.scope.systems.join(", ") : "all systems"}
          {message.scope.how === "guessed" && <> (guessed: {message.scope.reason})</>}
          {message.scope.how === "all" && message.scope.reason && <> (no guess: {message.scope.reason})</>}
        </p>
      )}
      {message.addedTerms && message.addedTerms.length > 0 && (
        <p className="hint">Query rewritten with: {message.addedTerms.join(", ")}</p>
      )}
      {message.citations && (
        <p className={`hint ${message.citations.valid ? "" : "bad"}`}>
          {message.citations.valid ? "All citations resolve to supplied passages." : `Unknown citations: ${message.citations.unknown.join(", ")}`}
          {" "}Cited claims: {message.citations.cited_claims}/{message.citations.claims}.
        </p>
      )}
      {message.passages.map((p) => (
        <div key={p.id} ref={(el) => { refs.current[p.handle] = el; }}
             className={`source ${highlight === p.handle ? "hl" : ""} ${cited.has(p.handle) ? "used" : ""}`}>
          <div className="source-top">
            <span className="handle">{p.handle}</span>
            <span className={`layer ${p.layer}`}>{p.layer}</span>
            <span className="kind">{p.kind}</span>
            <span className="score" title={JSON.stringify(p.ranks)}>{p.score.toFixed(3)}</span>
          </div>
          <div className="symbol" title={p.symbol}>{p.symbol}</div>
          <div className="loc" title={p.id}>{p.path} · lines {p.start_line}–{p.end_line}</div>
          <details>
            <summary>Excerpt</summary>
            <pre>{p.excerpt}</pre>
          </details>
        </div>
      ))}
    </>
  );
}

function ImpactView() {
  const [query, setQuery] = useState("owners.telephone");
  const [matches, setMatches] = useState<GraphNodeRef[]>([]);
  const [target, setTarget] = useState<GraphNodeRef | null>(null);
  const [items, setItems] = useState<ImpactItem[] | null>(null);
  const [scope, setScope] = useState<"all" | "schema">("all");
  const [error, setError] = useState<string | null>(null);

  async function find(e?: React.FormEvent) {
    e?.preventDefault();
    setError(null);
    try {
      const res = await searchNodes(query);
      setMatches(res.nodes);
      if (res.nodes.length) await pick(res.nodes[0]);
      else { setTarget(null); setItems(null); }
    } catch (err) {
      setError(String(err));
    }
  }

  async function pick(node: GraphNodeRef) {
    setTarget(node);
    const res = await fetchImpact(node.id);
    setItems(res.impacted);
  }

  return (
    <main className="impact">
      <form onSubmit={find} className="impact-form">
        <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Column, table, class, method or endpoint" />
        <button type="submit">Find impact</button>
      </form>
      {error && <p className="note error">{error}</p>}
      {matches.length > 1 && (
        <div className="matches">
          {matches.map((m) => (
            <button key={m.id} className={target?.id === m.id ? "on" : ""} onClick={() => pick(m)}>
              <span className={`layer ${m.layer}`}>{m.kind}</span> {m.name}
            </button>
          ))}
        </div>
      )}
      {target && items && (() => {
        const breaking = items.filter((it) => it.effect === "schema");
        const shown = scope === "schema" ? breaking : items;
        const layers = Object.entries(
          shown.reduce<Record<string, number>>((acc, it) => ({ ...acc, [it.layer]: (acc[it.layer] ?? 0) + 1 }), {}),
        );
        return (
          <section>
            <h2>
              Changing <code>{target.name}</code> ({target.kind}) affects {items.length} item{items.length === 1 ? "" : "s"}
            </h2>
            {items.length === 0 && <p className="hint">Nothing in the graph depends on it.</p>}
            {items.length > 0 && (
              <div className="impact-summary">
                <span className="scope" role="group" aria-label="Which effects to show">
                  <button className={scope === "all" ? "on" : ""} onClick={() => setScope("all")}>
                    Everything ({items.length})
                  </button>
                  <button className={scope === "schema" ? "on" : ""} onClick={() => setScope("schema")}>
                    May break ({breaking.length})
                  </button>
                </span>
                {layers.map(([layer, n]) => (
                  <span key={layer}><span className={`layer ${layer}`}>{layer}</span> {n}</span>
                ))}
                <span>
                  <b>breaks</b>: reads, writes or calls it and may fail. <b>data</b>: only its rows change, through
                  a job or procedure that copies them on.
                </span>
              </div>
            )}
            <ul className="impact-list">
              {shown.map((it) => (
                <li key={it.id} style={{ paddingLeft: `${Math.min(it.depth - 1, 4) * 16}px` }}>
                  <span className={`layer ${it.layer}`}>{it.kind}</span>
                  <span className="name">{it.name}</span>
                  <span className={`effect ${it.effect}`}>{it.effect === "schema" ? "breaks" : "data"}</span>
                  <span className={`conf ${it.confidence}`}>{it.confidence}</span>
                  <span className="via">via {it.via.map((v) => v.type).join(" → ")}</span>
                </li>
              ))}
            </ul>
          </section>
        );
      })()}
    </main>
  );
}
