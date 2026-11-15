import { useEffect, useState } from "react";
import { fetchEstateMap, fetchPassage, fetchTrace, type EstateMap, type MapEdge, type MapNode, type Neighbourhood } from "./api";
import { Lanes } from "./MapView";

type Direction = "upstream" | "downstream";

function exportDiagram(nodes: MapNode[], edges: MapEdge[], format: "mmd" | "json") {
  const ids = new Map(nodes.map((n, index) => [n.id, "n" + index]));
  const label = (s: string) => s.replace(/[^a-zA-Z0-9 _./:()-]/g, " ").trim();
  const lines = ["flowchart LR", ...nodes.map((n) => '  ' + ids.get(n.id) + '["' + label(n.name) + '"]')];
  for (const { src, dst, type, confidence } of edges) {
    if (ids.has(src) && ids.has(dst)) {
      lines.push("  " + ids.get(src) + (confidence === "possible" ? " -.-> " : " --> ") + "|" + label(type) + "| " + ids.get(dst));
    }
  }
  const data = format === "mmd" ? lines.join("\n") : JSON.stringify({ nodes, edges }, null, 2);
  const url = URL.createObjectURL(new Blob([data], { type: "text/plain;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "estate-lineage." + format;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function Evidence({ id }: { id: string }) {
  const [source, setSource] = useState<Awaited<ReturnType<typeof fetchPassage>> | null>(null);
  const [error, setError] = useState("");
  return <details onToggle={(event) => {
    if (event.currentTarget.open && !source) {
      setError("");
      fetchPassage(id).then(setSource).catch((err: unknown) => setError(String(err)));
    }
  }}>
    <summary>Source evidence</summary>
    {source && <><p className="loc">{source.path}{source.start_line > 0 && <> · lines {source.start_line}–{source.end_line}</>}</p>
      <pre>{source.text}</pre></>}
    {error && <p className="note error">{error}</p>}
  </details>;
}

export function LineageView({ systems = [], initialId = "", compact = false }: {
  systems?: string[]; initialId?: string; compact?: boolean;
}) {
  const [target, setTarget] = useState(initialId);
  const [direction, setDirection] = useState<Direction>("upstream");
  const [system, setSystem] = useState(systems.includes("commerceops") ? "commerceops" : "");
  const [kind, setKind] = useState("");
  const [groupBy, setGroupBy] = useState<"system" | "workspace">("system");
  const [workspace, setWorkspace] = useState("");
  const [nameFilter, setNameFilter] = useState("");
  const [map, setMap] = useState<Neighbourhood | EstateMap | null>(null);
  const [groupKinds, setGroupKinds] = useState<string[]>([]);
  const [selected, setSelected] = useState<MapNode | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let current = true;
    setMap(null);
    setBusy(true);
    setSelected(null);
    setError("");
    const request = target ? fetchTrace(target, direction) : fetchEstateMap(system, kind, groupBy, workspace);
    request.then((value) => {
      if (!current) return;
      setMap(value);
      if ("groups" in value) {
        const groups = (value as EstateMap).groups;
        setGroupKinds([...new Set(Object.values(groups).flatMap((group) => Object.keys(group)))].sort());
      }
    }).catch((err: unknown) => {
      if (current) setError(String(err));
    }).finally(() => {
      if (current) setBusy(false);
    });
    return () => { current = false; };
  }, [target, direction, system, kind, groupBy, workspace]);

  const matching = map?.nodes.filter((n) => !nameFilter || n.name.toLowerCase().includes(nameFilter.toLowerCase())) ?? [];
  const evidenceId = selected && (selected.evidence_id ?? selected.passage_id ?? map?.edges.find((e) =>
    (e.src === selected.id || e.dst === selected.id) && e.evidence)?.evidence);
  const overview = map && "groups" in map ? map as EstateMap : null;

  return <section className={compact ? "map compact lineage-view" : "map lineage-view"} aria-label="Estate lineage">
    <div className="map-controls">
      {!target && <><label>System <select aria-label="System" value={system} onChange={(e) => {
        setSystem(e.target.value); setKind(""); setGroupKinds([]); setWorkspace("");
      }}>
        <option value="">All systems</option>
        {systems.map((id) => <option key={id} value={id}>{id}</option>)}
      </select></label>
        <label>Asset type <select aria-label="Asset type" value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">All asset types</option>
          {groupKinds.map((k) => <option key={k} value={k}>{k.replaceAll("_", " ")}</option>)}
        </select></label>
        <label>Group by <select aria-label="Group by" value={groupBy} onChange={(e) => setGroupBy(e.target.value as "system" | "workspace")}>
          <option value="system">System</option><option value="workspace">Power BI workspace</option>
        </select></label>
        <label>Workspace <select aria-label="Workspace" value={workspace} onChange={(e) => setWorkspace(e.target.value)}>
          <option value="">All workspaces and other assets</option>
          {overview?.workspaces.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
        </select></label></>}
      {target && <><button type="button" aria-pressed={direction === "upstream"} onClick={() => setDirection("upstream")}>Sources and schedules</button>
        <button type="button" aria-pressed={direction === "downstream"} onClick={() => setDirection("downstream")}>Affected reports</button>
        {!compact && <button type="button" onClick={() => { setTarget(""); setNameFilter(""); }}>Estate overview</button>}</>}
      {map && map.nodes.length > 0 && <>
        <button type="button" onClick={() => exportDiagram(map.nodes, map.edges, "mmd")}>Download Mermaid</button>
        <button type="button" onClick={() => exportDiagram(map.nodes, map.edges, "json")}>Download JSON</button>
      </>}
    </div>
    {busy && <p className="hint" role="status">Loading lineage…</p>}
    {error && <p className="note error">{error}</p>}
    {map && <div className="map-body">
      <div className="map-canvas">
        <h2>{map.center?.name ?? "Estate overview"}</h2>
        {map.truncated && <p className="hint">The view reached its limit. Filter by asset type or open a focused trace.</p>}
        {overview ? Object.entries(overview.group_nodes).map(([key, ids]) => {
          const included = new Set(ids);
          return <div key={key} className="estate-group">
            <h3>{overview.group_labels[key]} <span className="hint">({ids.length} assets)</span></h3>
            <Lanes nodes={map.nodes.filter((n) => included.has(n.id))}
              edges={map.edges.filter((e) => included.has(e.src) && included.has(e.dst))}
              center="" effects={new Map()} selected={selected?.id ?? null} onPick={setSelected} />
          </div>;
        }) : <Lanes nodes={map.nodes} edges={map.edges} center={target} effects={new Map()}
          selected={selected?.id ?? null} onPick={setSelected} />}
        {overview && <p className="hint">Shared models can appear in each workspace that uses them. Open a focused trace to follow connections across groups.</p>}
        <p className="hint">Arrows point from an asset to what it uses, except write edges. Dashed links are possible.</p>
      </div>
      <aside className="map-side">
        {selected && <div className="map-node">
          <span className={"layer " + selected.layer}>{selected.kind.replaceAll("_", " ")}</span>
          <h3>{selected.name}</h3>
          {selected.path && <p className="loc">{selected.source} / {selected.path}</p>}
          {evidenceId && <Evidence key={evidenceId} id={evidenceId} />}
          {selected.evidence_kind === "reference" && <p className="hint">This evidence references the asset; its definition was not imported.</p>}
          {!evidenceId && <p className="hint">No source evidence is available for this asset.</p>}
          {target !== selected.id && <button type="button" onClick={() => {
            setTarget(selected.id); setNameFilter("");
          }}>Trace this asset</button>}
        </div>}
        <input type="search" aria-label="Filter displayed assets" placeholder="Filter displayed assets" value={nameFilter}
          onChange={(e) => setNameFilter(e.target.value)} />
        <ul className="impact-list small">
          {matching.map((n) => <li key={n.id}><button type="button" onClick={() => setSelected(n)}>{n.name}</button>
            <span className="hint">{n.source} · {n.kind.replaceAll("_", " ")}</span></li>)}
        </ul>
      </aside>
    </div>}
  </section>;
}
