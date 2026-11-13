import { useEffect, useState } from "react";
import { DataView } from "./DataView";
import { type MapPreset, MapView } from "./MapView";
import {
  type AiInventory,
  type ApiRow,
  type BiModel,
  type SchemaObject,
  type SpringRow,
  fetchAiInventory,
  fetchApiMap,
  fetchBiModels,
  fetchSchema,
  fetchSpringMap,
} from "./api";

/** Audience workspaces: one entry point per audience, each built on the same graph, tools and agents. */

type Panel = "callpaths" | "spring" | "ai" | "api" | "schema" | "bi";
interface Audience {
  id: string;
  title: string;
  blurb: string;
  panel: Panel;
  questions: string[];
  dataQuestions?: string[];
}

const AUDIENCES: Audience[] = [
  { id: "software", title: "Software developers", panel: "callpaths",
    blurb: "Search the code with file and line citations; follow call paths; see what a change touches.",
    questions: ["Where is a new owner saved, and who calls it?", "How is a new pet validated before it is saved?"] },
  { id: "java", title: "Java developers", panel: "spring",
    blurb: "The Spring map: endpoint → controller → repository → entity → table, and JPA mappings.",
    questions: ["Which endpoints break if I rename the owner's lastName field?", "Which Java entity maps to the visits table?"] },
  { id: "ai", title: "AI developers", panel: "ai",
    blurb: "This assistant's prompts, free models, agents and the tools each may call; MCP access from your IDE.",
    questions: ["Which agent may file a change ticket, and what must happen first?"] },
  { id: "product", title: "Product developers", panel: "api",
    blurb: "The REST API from its OpenAPI spec, the schemas it uses, and the code endpoints behind each path.",
    questions: ["What would adding a cancel-visit option touch?", "Which operations return an Owner?"] },
  { id: "data", title: "Data engineers and DBAs", panel: "schema",
    blurb: "Schema explorer, SQL and ETL lineage, schema-change impact, and read-only questions on the sample data.",
    questions: ["What loads the Sales.Orders table, and when does it run?"],
    dataQuestions: ["How many orders were placed in each month of 2016?", "Which supplier supplies the most stock items?"] },
  { id: "bi", title: "BI developers and analysts", panel: "bi",
    blurb: "Power BI models: tables and their sources, measures and their DAX, visuals and their fields; verified numbers.",
    questions: ["Which reports use owners.telephone, and how is Owners Without Phone calculated?"],
    dataQuestions: ["What were invoiced sales by customer category in 2016?", "Which pet types have had visits, and how many?"] },
];

export function WorkspaceView({ systems, sandboxes, onAsk }: { systems: string[]; sandboxes: string[]; onAsk: (q: string) => void }) {
  const [audience, setAudience] = useState<Audience | null>(null);
  if (!audience) {
    return (
      <main className="workspaces">
        <h1>Pick your workspace</h1>
        <p className="hint">Every workspace reads the same graph across code, data, ETL and Power BI; only the starting point differs.</p>
        <div className="audience-grid">
          {AUDIENCES.map((a) => (
            <button key={a.id} className="audience" onClick={() => setAudience(a)}>
              <b>{a.title}</b>
              <span>{a.blurb}</span>
            </button>
          ))}
        </div>
      </main>
    );
  }
  return (
    <main className="workspaces">
      <div className="ws-head">
        <button className="link-button" onClick={() => setAudience(null)}>← All workspaces</button>
        <h1>{audience.title}</h1>
        <p className="hint">{audience.blurb}</p>
        <div className="examples">
          {audience.questions.map((q) => <button key={q} onClick={() => onAsk(q)} title="Ask in the Ask tab">{q}</button>)}
        </div>
      </div>
      {audience.panel === "callpaths" && (
        <MapView compact preset={{ query: "OwnerController.processFindForm", mode: "dependencies", layers: ["code", "data"] }} />
      )}
      {audience.panel === "spring" && <SpringPanel />}
      {audience.panel === "ai" && <AiPanel />}
      {audience.panel === "api" && <ApiPanel />}
      {audience.panel === "schema" && <SchemaPanel systems={systems} sandboxes={sandboxes} examples={audience.dataQuestions ?? []} />}
      {audience.panel === "bi" && <BiPanel sandboxes={sandboxes} examples={audience.dataQuestions ?? []} />}
    </main>
  );
}

function useLoad<T>(load: () => Promise<T>): [T | null, string | null] {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    load().then(setData).catch((e) => setError(String(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return [data, error];
}

function SpringPanel() {
  const [data, error] = useLoad(fetchSpringMap);
  const [preset, setPreset] = useState<MapPreset | null>(null);
  return (
    <section>
      <h2>Spring map</h2>
      {error && <p className="note error">{error}</p>}
      <div className="table-scroll">
        <table className="result">
          <thead><tr><th>Endpoint</th><th>Handler</th><th>Repositories</th><th>Entities</th><th>Tables</th><th /></tr></thead>
          <tbody>
            {(data?.rows ?? []).map((r: SpringRow) => (
              <tr key={r.id}>
                <td><code>{r.endpoint}</code></td><td>{r.handler.join(", ")}</td><td>{r.repositories.join(", ") || "—"}</td>
                <td>{r.entities.join(", ") || "—"}</td><td>{r.tables.join(", ") || "—"}</td>
                <td><button className="link-button" onClick={() => setPreset({ query: r.endpoint, mode: "dependencies", layers: ["code", "data"] })}>map</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {preset && <MapView compact preset={preset} />}
    </section>
  );
}

function AiPanel() {
  const [inv, error] = useLoad<AiInventory>(fetchAiInventory);
  if (error) return <p className="note error">{error}</p>;
  if (!inv) return <p className="hint">Loading…</p>;
  return (
    <section>
      <h2>Models (free only)</h2>
      <p>Chain, in order: {inv.models.chain.map((m) => <code key={m} className="chip">{m}</code>)} · temperature {inv.models.temperature} · max tokens {inv.models.max_tokens}</p>
      <h2>Agents and their tools</h2>
      <table className="result">
        <thead><tr><th>Agent</th><th>Tools it may call</th><th>Writes</th></tr></thead>
        <tbody>{inv.agents.map((a) => <tr key={a.agent}><td>{a.agent}</td><td>{a.tools.join(", ")}</td><td>{a.writes.join(", ") || "—"}</td></tr>)}</tbody>
      </table>
      <p className="hint">MCP servers (stdio for an IDE agent: <code>eai mcp &lt;server&gt;</code>): {inv.mcp_servers.join(", ")}</p>
      <h2>Prompts</h2>
      <table className="result">
        <thead><tr><th>Prompt</th><th>Version</th><th>Role</th><th>Rules</th><th>Examples</th></tr></thead>
        <tbody>{inv.prompts.map((p) => <tr key={p.id}><td><code>{p.file}</code></td><td>{p.version}</td><td>{p.role}</td><td>{p.constraints}</td><td>{p.examples}</td></tr>)}</tbody>
      </table>
    </section>
  );
}

function ApiPanel() {
  const [data, error] = useLoad(fetchApiMap);
  return (
    <section>
      <h2>API map</h2>
      {error && <p className="note error">{error}</p>}
      <div className="table-scroll">
        <table className="result">
          <thead><tr><th>Operation</th><th>ID</th><th>Schemas</th><th>Code endpoint with the same path</th></tr></thead>
          <tbody>
            {(data?.rows ?? []).map((r: ApiRow) => (
              <tr key={r.id}><td><code>{r.operation}</code></td><td>{r.operation_id}</td><td>{r.schemas.join(", ")}</td>
                <td>{r.code_endpoints.join(", ") || "—"}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="hint">The spec is Spring PetClinic REST's; the Thymeleaf application serves a few of the same paths.</p>
    </section>
  );
}

function SchemaPanel({ systems, sandboxes, examples }: { systems: string[]; sandboxes: string[]; examples: string[] }) {
  const [system, setSystem] = useState(systems.includes("wideworldimporters") ? "wideworldimporters" : systems[0] ?? "");
  const [objects, setObjects] = useState<SchemaObject[]>([]);
  const [filter, setFilter] = useState("");
  const [preset, setPreset] = useState<MapPreset | null>(null);
  useEffect(() => {
    if (system) fetchSchema(system).then((r) => setObjects(r.objects)).catch(() => setObjects([]));
  }, [system]);
  const shown = objects.filter((o) => o.name.includes(filter.toLowerCase())).slice(0, 80);
  return (
    <section>
      <h2>Verified data answers</h2>
      <DataView sandboxes={sandboxes} examples={examples} />
      <h2>Schema explorer</h2>
      <div className="map-controls">
        <label>System <select value={system} onChange={(e) => setSystem(e.target.value)}>{systems.map((s) => <option key={s}>{s}</option>)}</select></label>
        <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter tables and views…" />
      </div>
      <div className="table-scroll">
        <table className="result">
          <thead><tr><th>Table or view</th><th>Kind</th><th>Columns</th><th>Rows in the sample</th><th>Used by</th><th /></tr></thead>
          <tbody>
            {shown.map((o) => (
              <tr key={o.id}><td><code>{o.name}</code></td><td>{o.kind}</td><td title={o.columns.join(", ")}>{o.columns.length}</td>
                <td>{o.sample_rows ?? "—"}</td><td>{o.used_by}</td>
                <td><button className="link-button" onClick={() => setPreset({ query: o.name, mode: "impact" })}>impact</button>{" "}
                  <button className="link-button" onClick={() => setPreset({ query: o.name, mode: "dependencies", layers: ["data", "etl"] })}>lineage</button></td></tr>
            ))}
          </tbody>
        </table>
      </div>
      {preset && <MapView compact preset={preset} />}
    </section>
  );
}

function BiPanel({ sandboxes, examples }: { sandboxes: string[]; examples: string[] }) {
  const [data, error] = useLoad(fetchBiModels);
  const [preset, setPreset] = useState<MapPreset | null>(null);
  return (
    <section>
      {error && <p className="note error">{error}</p>}
      {(data?.models ?? []).map((m: BiModel) => (
        <details key={m.id} open={m.model === "ClinicOperations"} className="bi-model">
          <summary><b>{m.model}</b> · {m.tables.length} tables · {m.measures.length} measures · {m.visuals.length} visuals</summary>
          <h3>Tables and their sources</h3>
          <ul>{m.tables.map((t) => <li key={t.id}><code>{t.table}</code> reads {t.reads.join(", ") || "(source not parsed)"} · {t.columns} columns</li>)}</ul>
          {m.measures.length > 0 && (
            <>
              <h3>Measures</h3>
              {m.measures.map((x) => (
                <div key={x.id} className="measure">
                  <code>{x.measure}</code> <button className="link-button" onClick={() => setPreset({ query: x.measure.replace(/^\[|\]$/g, ""), mode: "dependencies" })}>lineage</button>
                  {x.dax && <pre className="sql">{x.dax}</pre>}
                </div>
              ))}
            </>
          )}
          <h3>Visuals</h3>
          <ul>{m.visuals.map((v) => <li key={v.id}>{v.visual} {v.fields.length > 0 && <>· {v.fields.join(", ")}</>}</li>)}</ul>
        </details>
      ))}
      {preset && <MapView compact preset={preset} />}
      <h2>Verified data answers</h2>
      <DataView sandboxes={sandboxes} examples={examples} />
    </section>
  );
}
