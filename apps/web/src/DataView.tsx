import { useState } from "react";
import { Answer } from "./Answer";
import { type DataAnswer, askData } from "./api";

/** Verified data answers: a question becomes one checked SELECT on a sample database, and every number in
 * the answer is traced to the query result by code. */

const STATUS: Record<DataAnswer["status"], { label: string; cls: string; hint: string }> = {
  verified: { label: "verified", cls: "ok", hint: "Every number in the answer appears in the query result." },
  not_verified: { label: "not verified", cls: "warn", hint: "The answer has numbers the result does not hold; read the table instead." },
  unanswerable: { label: "not in the data", cls: "muted", hint: "The sample database does not record what was asked." },
  error: { label: "no answer", cls: "bad", hint: "No query the sandbox accepts could be written, or no free model answered." },
};

export function DataView({ sandboxes, examples = [], defaultSystem = "" }: { sandboxes: string[]; examples?: string[]; defaultSystem?: string }) {
  const [question, setQuestion] = useState("");
  const [system, setSystem] = useState(defaultSystem);
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<DataAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function ask(q: string) {
    if (!q.trim() || busy) return;
    setQuestion(q);
    setBusy(true);
    setError(null);
    setAnswer(null);
    try {
      setAnswer(await askData(q.trim(), system || undefined));
    } catch (err) {
      setError(String(err).replace(/^Error: /, ""));
    } finally {
      setBusy(false);
    }
  }

  const s = answer ? STATUS[answer.status] : null;
  return (
    <section className="data-view">
      <form className="impact-form" onSubmit={(e) => { e.preventDefault(); ask(question); }}>
        <input value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="Ask a question about the sample data…" />
        {sandboxes.length > 1 && (
          <select value={system} onChange={(e) => setSystem(e.target.value)} aria-label="Sample database">
            <option value="">Pick the database for me</option>
            {sandboxes.map((x) => <option key={x} value={x}>{x}</option>)}
          </select>
        )}
        <button type="submit" disabled={busy || !question.trim()}>{busy ? "Answering…" : "Ask the data"}</button>
      </form>
      {examples.length > 0 && !answer && !busy && (
        <div className="examples">
          {examples.map((e) => <button key={e} onClick={() => ask(e)}>{e}</button>)}
        </div>
      )}
      {error && <p className="note error">{error}</p>}
      {busy && <p className="hint">Writing and checking the query, then the answer (free models can take a minute)…</p>}
      {answer && s && (
        <div className="data-answer">
          <p className="data-status">
            <span className={`badge ${s.cls}`} title={s.hint}>{s.label}</span>
            <span className="hint">{answer.system} · {answer.seconds.toFixed(1)} s · {answer.calls.length} model call{answer.calls.length === 1 ? "" : "s"}
              {answer.calls.length > 0 && <> · {[...new Set(answer.calls.map((c) => c.served_by ?? "?"))].join(", ")}</>}</span>
          </p>
          <Answer text={answer.text} onCite={() => document.getElementById("data-result")?.scrollIntoView({ behavior: "smooth" })} />
          {answer.untraced.length > 0 && (
            <p className="note warn">Not in the result: {answer.untraced.join(", ")}. Trust the table below, not those numbers.</p>
          )}
          {answer.sql && (
            <>
              <h3>Query [Q1]</h3>
              <pre className="sql">{answer.sql}</pre>
              <div id="data-result" className="table-scroll">
                <table className="result">
                  <thead><tr>{answer.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
                  <tbody>
                    {answer.rows.slice(0, 50).map((r, i) => (
                      <tr key={i}>{r.map((v, j) => <td key={j}>{v === null ? "—" : String(v)}</td>)}</tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="hint">
                {answer.rows.length} row{answer.rows.length === 1 ? "" : "s"}{answer.truncated && " (cut at the row limit)"}.
                Read only: one SELECT, checked by the sandbox before it ran.
              </p>
            </>
          )}
          {answer.attempts.length > 1 && (
            <details>
              <summary>{answer.attempts.length} attempts</summary>
              <ul>{answer.attempts.map((a, i) => <li key={i}><code>{a.sql || "(no SQL)"}</code> — {a.ok ? `ran, ${a.rows} rows` : `${a.code}: ${a.error}`}</li>)}</ul>
            </details>
          )}
          {answer.schema_tables.length > 0 && <p className="hint">Tables shown to the model: {answer.schema_tables.join(", ")}</p>}
        </div>
      )}
    </section>
  );
}
