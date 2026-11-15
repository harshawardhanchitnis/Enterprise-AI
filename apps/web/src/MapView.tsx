import { useEffect, useId, useMemo, useState } from "react";
import {
  type GraphNodeRef,
  type ImpactItem,
  type Layer,
  type MapEdge,
  type MapNode,
  fetchDependencies,
  fetchImpactWith,
  fetchNeighbourhood,
  searchNodes,
} from "./api";

/** The unified map explorer: one graph across code, data, ETL and Power BI, drawn in lanes by layer.
 * Every box and line comes from the dependency graph; nothing is drawn by a model. */

const LANES: Layer[] = ["code", "api", "data", "etl", "bi", "doc"];
const LANE_TITLES: Record<string, string> = { code: "Code", api: "API spec", data: "Database", etl: "ETL", bi: "Power BI", doc: "Docs" };
type Mode = "neighbours" | "impact" | "dependencies";
const MAX_DRAWN = 60;

export interface MapPreset {
  query: string;
  mode?: Mode;
  layers?: Layer[];
}

export function MapView({ preset, compact = false }: { preset?: MapPreset; compact?: boolean }) {
  const [query, setQuery] = useState(preset?.query ?? "owners.telephone");
  const [matches, setMatches] = useState<GraphNodeRef[]>([]);
  const [target, setTarget] = useState<{ id: string; name: string; kind: string; layer: Layer } | null>(null);
  const [mode, setMode] = useState<Mode>(preset?.mode ?? "impact");
  const [layers, setLayers] = useState<Layer[]>(preset?.layers ?? LANES);
  const [lineage, setLineage] = useState(false);
  const [depth, setDepth] = useState(1);
  const [nodes, setNodes] = useState<MapNode[]>([]);
  const [edges, setEdges] = useState<MapEdge[]>([]);
  const [items, setItems] = useState<ImpactItem[] | null>(null);
  const [selected, setSelected] = useState<MapNode | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [truncated, setTruncated] = useState(false);

  async function find(e?: React.FormEvent) {
    e?.preventDefault();
    setError(null);
    try {
      const res = await searchNodes(query);
      setMatches(res.nodes);
      if (res.nodes.length) setTarget(res.nodes[0]);
      else setError(`No graph object matches “${query}”.`);
    } catch (err) {
      setError(String(err));
    }
  }

  useEffect(() => {
    find();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preset?.query]);

  useEffect(() => {
    if (!target) return;
    let live = true;
    (async () => {
      try {
        if (mode === "neighbours") {
          const res = await fetchNeighbourhood(target.id, depth, layers);
          if (!live) return;
          setNodes(res.nodes);
          setEdges(res.edges);
          setItems(null);
          setTruncated(res.truncated);
        } else {
          const list = mode === "impact" ? (await fetchImpactWith(target.id, lineage)).impacted : (await fetchDependencies(target.id)).dependencies;
          if (!live) return;
          const kept = list.filter((it) => layers.includes(it.layer));
          const drawn = kept.slice(0, MAX_DRAWN);
          const ids = new Set([target.id, ...drawn.map((d) => d.id)]);
          const center: MapNode = { id: target.id, kind: target.kind, layer: target.layer, name: target.name, path: null, source: null };
          setNodes([center, ...drawn.map((d) => ({ id: d.id, kind: d.kind, layer: d.layer, name: d.name, path: d.path, source: null }))]);
          const seen = new Set<string>();
          const es: MapEdge[] = [];
          for (const it of drawn)
            for (const v of it.via) {
              const key = `${v.src}|${v.dst}|${v.type}`;
              if (ids.has(v.src) && ids.has(v.dst) && !seen.has(key)) {
                seen.add(key);
                es.push({ src: v.src, dst: v.dst, type: v.type, confidence: v.confidence });
              }
            }
          setEdges(es);
          setItems(kept);
          setTruncated(kept.length > MAX_DRAWN);
        }
        setSelected(null);
      } catch (err) {
        if (live) setError(String(err));
      }
    })();
    return () => {
      live = false;
    };
  }, [target, mode, layers, lineage, depth]);

  const toggleLayer = (l: Layer) => setLayers((ls) => (ls.includes(l) ? ls.filter((x) => x !== l) : [...ls, l]));
  const effects = useMemo(() => new Map((items ?? []).map((i) => [i.id, i])), [items]);

  return (
    <main className={`map ${compact ? "compact" : ""}`}>
      <form onSubmit={find} className="impact-form">
        <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Column, table, class, method, endpoint, measure, ETL step…" />
        <button type="submit">Find</button>
      </form>
      {error && <p className="note error">{error}</p>}
      {matches.length > 1 && (
        <div className="matches">
          {matches.map((m) => (
            <button key={m.id} className={target?.id === m.id ? "on" : ""} onClick={() => setTarget(m)}>
              <span className={`layer ${m.layer}`}>{m.kind}</span> {m.name}
            </button>
          ))}
        </div>
      )}
      {target && (
        <div className="map-controls">
          <span className="scope" role="group" aria-label="What to show">
            <button className={mode === "impact" ? "on" : ""} onClick={() => setMode("impact")}>What breaks if it changes</button>
            <button className={mode === "dependencies" ? "on" : ""} onClick={() => setMode("dependencies")}>What it depends on</button>
            <button className={mode === "neighbours" ? "on" : ""} onClick={() => setMode("neighbours")}>Neighbours</button>
          </span>
          {mode === "impact" && (
            <label className="check"><input type="checkbox" checked={lineage} onChange={(e) => setLineage(e.target.checked)} /> also rows that change (data lineage)</label>
          )}
          {mode === "neighbours" && (
            <label>Hops <select value={depth} onChange={(e) => setDepth(Number(e.target.value))}>{[1, 2, 3].map((d) => <option key={d}>{d}</option>)}</select></label>
          )}
          <span className="lane-filter" aria-label="Layers">
            {LANES.map((l) => (
              <button key={l} className={`layer-toggle ${layers.includes(l) ? "on" : ""}`} onClick={() => toggleLayer(l)}>
                <span className={`layer ${l}`}>{l}</span>
              </button>
            ))}
          </span>
        </div>
      )}
      {target && (
        <section className="map-body">
          <div className="map-canvas">
            <h2>
              {mode === "impact" ? "Changing" : mode === "dependencies" ? "What" : "Around"} <code>{target.name}</code>
              {mode === "impact" && <> affects {items?.length ?? 0} object{items?.length === 1 ? "" : "s"}</>}
              {mode === "dependencies" && <> depends on: {items?.length ?? 0}</>}
              {truncated && <span className="hint"> (first {nodes.length - 1} drawn)</span>}
            </h2>
            <Lanes nodes={nodes} edges={edges} center={target.id} effects={effects} selected={selected?.id ?? null}
                   onPick={(n) => setSelected(n)} />
            <p className="hint">Arrows point from an object to what it depends on. Dashed: possible (inferred, not parsed).</p>
          </div>
          <aside className="map-side">
            {selected ? (
              <div className="map-node">
                <span className={`layer ${selected.layer}`}>{selected.kind}</span>
                <h3>{selected.name}</h3>
                {selected.path && <p className="loc">{selected.path}</p>}
                {effects.get(selected.id) && (
                  <p className="hint">
                    Reached via {effects.get(selected.id)!.via.map((v) => v.type).join(" → ")} ({effects.get(selected.id)!.confidence})
                  </p>
                )}
                <div className="row-buttons">
                  <button onClick={() => { setTarget(selected); setMode("impact"); }}>What breaks</button>
                  <button onClick={() => { setTarget(selected); setMode("dependencies"); }}>Depends on</button>
                  <button onClick={() => { setTarget(selected); setMode("neighbours"); }}>Neighbours</button>
                </div>
              </div>
            ) : (
              <p className="hint">Select a box to see where it is defined and to explore from it.</p>
            )}
            {items && mode !== "neighbours" && (
              <ul className="impact-list small">
                {items.map((it) => (
                  <li key={it.id} onClick={() => setSelected({ id: it.id, kind: it.kind, layer: it.layer, name: it.name, path: it.path, source: null })}>
                    <span className={`layer ${it.layer}`}>{it.kind}</span>
                    <span className="name">{it.name}</span>
                    {mode === "impact" && <span className={`effect ${it.effect}`}>{it.effect === "schema" ? "breaks" : "data"}</span>}
                    <span className={`conf ${it.confidence}`}>{it.confidence}</span>
                  </li>
                ))}
              </ul>
            )}
          </aside>
        </section>
      )}
    </main>
  );
}

const LANE_W = 250;
const BOX_W = 214;
const BOX_H = 30;
const ROW_H = 40;
const TOP = 34;

export function Lanes({ nodes, edges, center, effects, selected, onPick }: {
  nodes: MapNode[];
  edges: MapEdge[];
  center: string;
  effects: Map<string, ImpactItem>;
  selected: string | null;
  onPick: (n: MapNode) => void;
}) {
  const diagramId = useId().replaceAll(":", "");
  const arrowId = diagramId + "-arrow";
  const clipId = diagramId + "-label";
  const lanes = LANES.filter((l) => nodes.some((n) => n.layer === l));
  const pos = new Map<string, { x: number; y: number }>();
  const byLane: Record<string, MapNode[]> = {};
  for (const l of lanes)
    byLane[l] = nodes
      .filter((n) => n.layer === l)
      .sort((a, b) => (a.id === center ? -1 : b.id === center ? 1 : a.kind.localeCompare(b.kind) || a.name.localeCompare(b.name)));
  lanes.forEach((l, li) => byLane[l].forEach((n, ri) => pos.set(n.id, { x: 12 + li * LANE_W, y: TOP + ri * ROW_H })));
  const height = TOP + Math.max(1, ...lanes.map((l) => byLane[l].length)) * ROW_H + 10;
  const width = Math.max(1, lanes.length) * LANE_W;
  if (!nodes.length) return <p className="hint">Nothing to draw with these layers.</p>;
  return (
    <div className="lanes-scroll">
      <svg width={width} height={height} className="lanes" role="img" aria-label="Dependency map">
        <defs>
          <clipPath id={clipId}><rect x={5} y={1} width={BOX_W - 10} height={BOX_H - 2} /></clipPath>
          <marker id={arrowId} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" className="arrowhead" />
          </marker>
        </defs>
        {lanes.map((l, li) => (
          <g key={l}>
            <rect x={li * LANE_W + 4} y={4} width={LANE_W - 8} height={height - 8} rx={8} className={`lane-bg ${l}`} />
            <text x={li * LANE_W + 14} y={22} className="lane-title">{LANE_TITLES[l]}</text>
          </g>
        ))}
        {edges.map((e, i) => {
          const a = pos.get(e.src);
          const b = pos.get(e.dst);
          if (!a || !b) return null;
          const sameLane = a.x === b.x;
          const x1 = a.x + (b.x >= a.x && !sameLane ? BOX_W : sameLane ? BOX_W : 0);
          const x2 = b.x + (b.x > a.x ? 0 : BOX_W);
          const y1 = a.y + BOX_H / 2;
          const y2 = b.y + BOX_H / 2;
          const bend = sameLane ? 40 : Math.max(30, Math.abs(x2 - x1) / 2);
          const d = sameLane
            ? `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 + bend} ${y2}, ${x2} ${y2}`
            : `M ${x1} ${y1} C ${x1 + (x2 > x1 ? bend : -bend)} ${y1}, ${x2 - (x2 > x1 ? bend : -bend)} ${y2}, ${x2} ${y2}`;
          return (
            <path key={i} d={d} className={`edge ${e.confidence === "possible" ? "possible" : ""}`} markerEnd={`url(#${arrowId})`}>
              <title>{e.type}{e.confidence === "possible" ? " (possible)" : ""}</title>
            </path>
          );
        })}
        {nodes.map((n) => {
          const p = pos.get(n.id)!;
          const eff = effects.get(n.id);
          const label = n.name.length > 30 ? n.name.slice(0, 29) + "…" : n.name;
          return (
            <g key={n.id} className={`map-box ${n.id === center ? "center" : ""} ${selected === n.id ? "selected" : ""} ${eff?.effect ?? ""} ${eff?.confidence ?? ""}`}
               transform={`translate(${p.x},${p.y})`} onClick={() => onPick(n)} tabIndex={0}
               onKeyDown={(ev) => { if (ev.key === "Enter") onPick(n); }}>
              <rect width={BOX_W} height={BOX_H} rx={6} />
              <text x={8} y={19} clipPath={`url(#${clipId})`}><tspan className="box-kind">{n.kind.replaceAll("_", " ")}</tspan> {label}</text>
              <title>{`${n.kind} ${n.name}${eff ? ` · ${eff.effect === "schema" ? "may break" : "rows change"} · ${eff.confidence}` : ""}`}</title>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
