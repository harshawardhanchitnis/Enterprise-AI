import { useEffect, useState } from "react";
import { Answer } from "./Answer";
import { type BusinessMetric, type DataAnswer, type QualityReport, type ReportImpact, type OperationalNote, askData, fetchMetrics, fetchQuality } from "./api";

/** Verified data answers: a question becomes one checked SELECT on a sample database, and every number in
 * the answer is traced to the query result by code. */

const STATUS: Record<DataAnswer["status"], { label: string; cls: string; hint: string }> = {
  verified: { label: "verified", cls: "ok", hint: "Every number in the answer appears in the query result." },
  not_verified: { label: "not verified", cls: "warn", hint: "The answer has numbers the result does not hold; read the table instead." },
  unanswerable: { label: "not in the data", cls: "muted", hint: "The sample database does not record what was asked." },
  error: { label: "no answer", cls: "bad", hint: "No query the sandbox accepts could be written, or no free model answered." },
};

export function DataView({ sandboxes, examples = [], defaultSystem = "", onTrace }: {
  sandboxes: string[]; examples?: string[]; defaultSystem?: string; onTrace?: (id: string) => void;
}) {
  const [question, setQuestion] = useState("");
  const [system, setSystem] = useState(defaultSystem);
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<DataAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [metrics, setMetrics] = useState<BusinessMetric[]>([]);
  const [metricKey, setMetricKey] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [quality, setQuality] = useState<QualityReport | null>(null);
  const [qualityBusy, setQualityBusy] = useState(false);
  const [qualityError, setQualityError] = useState("");
  const metric = metrics.find((m) => m.system + "/" + m.id === metricKey);
  const qualitySystem = metric?.system ?? (system || (sandboxes.includes("commerceops") ? "commerceops" : sandboxes[0]));

  useEffect(() => {
    let current = true;
    fetchMetrics().then((r) => { if (current) setMetrics(r.metrics); }).catch(() => {});
    return () => { current = false; };
  }, []);

  async function ask(q: string, selected?: BusinessMetric) {
    if ((!q.trim() && !selected) || busy) return;
    setQuestion(q);
    setBusy(true);
    setError(null);
    setAnswer(null);
    try {
      setAnswer(await askData(selected?.title ?? q.trim(), selected?.system ?? (system || undefined),
        selected?.id, selected ? start : undefined, selected ? end : undefined));
    } catch (err) {
      setError(String(err).replace(/^Error: /, ""));
    } finally {
      setBusy(false);
    }
  }

  async function checkQuality() {
    if (!qualitySystem || qualityBusy) return;
    setQuality(null);
    setQualityError("");
    setQualityBusy(true);
    try {
      setQuality(await fetchQuality(qualitySystem));
    } catch (err) {
      setQualityError(String(err).replace(/^Error: /, ""));
    } finally {
      setQualityBusy(false);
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
      {metrics.some((m) => sandboxes.includes(m.system)) && (
        <form className="metric-form" onSubmit={(e) => { e.preventDefault(); if (metric) ask(metric.title, metric); }}>
          <label>Business metric <select aria-label="Business metric" value={metricKey} onChange={(e) => setMetricKey(e.target.value)}>
            <option value="">Choose a defined metric</option>
            {metrics.filter((m) => sandboxes.includes(m.system)).map((m) =>
              <option key={m.system + "/" + m.id} value={m.system + "/" + m.id}>{m.title} · {m.system}</option>)}
          </select></label>
          {metric && <>
            <label>From <input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></label>
            <label>Through <input type="date" value={end} min={start || undefined} onChange={(e) => setEnd(e.target.value)} /></label>
            <button type="submit" disabled={busy}>Run metric</button>
            <p className="hint">{metric.description} Unit: {metric.unit}.</p>
          </>}
        </form>
      )}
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
          {answer.metric && <p className="hint">Executed the versioned metric definition · {answer.metric.source}</p>}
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
      {qualitySystem && onTrace && <section className="quality-view" aria-label="Data quality and job history">
        <h2>Data quality and job history</h2>
        <button type="button" disabled={qualityBusy} onClick={checkQuality}>
          {qualityBusy ? "Running checks…" : "Run checks for " + qualitySystem}
        </button>
        {qualityError && <p className="note error">{qualityError}</p>}
        {quality && <QualityResults report={quality} onTrace={onTrace} />}
      </section>}
    </section>
  );
}

function QualityResults({ report, onTrace }: { report: QualityReport; onTrace: (id: string) => void }) {
  const assetLinks = (assets: string[]) => <div className="examples">{assets.map((id) =>
    <button key={id} type="button" onClick={() => onTrace(id)}>Trace {id.split(":").slice(2).join(":")}</button>)}</div>;
  const impactDetails = (impact: ReportImpact, notes: OperationalNote[]) => <>
    <p className="hint">Potentially affected reports (dependency evidence; actual report values need investigation):</p>
    <div className="examples">{impact.reports.map((r) => <button type="button" key={r.id}
      onClick={() => onTrace(r.id)}>{r.name}</button>)}</div>
    {!impact.reports.length && <p className="hint">{impact.available ? "No downstream reports found in the imported graph." : "Report impact is unavailable."}</p>}
    {(impact.truncated || impact.unresolved_assets.length > 0) && <p className="note">Impact coverage is incomplete:
      {impact.truncated && " the trace reached its limit."}{impact.unresolved_assets.length > 0 && " Some linked assets have not been imported."}</p>}
    <div className="examples">{notes.map((n) => <button type="button" key={n.id}
      onClick={() => onTrace(n.id)}>Open {n.kind}: {n.title}</button>)}</div>
  </>;
  return <div>
    <h3>{report.system}</h3>
    <p className="hint">Checks executed {new Date(report.checked_at).toLocaleString()}</p>
    {!report.checks.length && !report.freshness.length && <p>No checks are configured for this sample database.</p>}
    {report.freshness.map((row) => <article key={row.id} className="quality-result">
      <strong>{row.title}</strong><span className={"badge " + (row.status === "stale" ? "warn" : "ok")}>{row.status}</span>
      <p>{row.job} · latest success {row.last_success ?? "unavailable"} · {row.age_hours ?? "unknown"} hours old (target {row.max_age_hours} h).</p>
      <p className="hint">{row.sample ? "Simulated snapshot" : "Snapshot"} {row.as_of}</p>
      {assetLinks(row.assets)}
      {impactDetails(row.impact, row.knowledge)}
    </article>)}
    {report.checks.map((row) => <article key={row.id} className="quality-result">
      <strong>{row.title}</strong><span className={"badge " + (row.status === "passed" ? "ok" : "bad")}>{row.status}</span>
      <p>{row.description}</p>
      <p className="hint">Observed {row.actual ?? "unavailable"} · expected {row.expected} · {row.source}</p>
      <p className="hint">Executed {new Date(row.checked_at).toLocaleString()}</p>
      {row.error && <p className="note error">{row.error}</p>}
      {assetLinks(row.assets)}
      {impactDetails(row.impact, row.knowledge)}
    </article>)}
    {!!report.runs.length && <>
      <h3>Recorded runs</h3>
      <ul>{report.runs.map((r, i) => <li key={r.job + r.finished_at + i}>{r.job} · {r.status} · {r.finished_at}
        {r.sample && " · simulated"}. {r.detail}</li>)}</ul>
    </>}
  </div>;
}
