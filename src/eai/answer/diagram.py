"""Answer diagrams: the model draws one, the graph checks it.

The answer may contain one block in this diagram format::

    ```diagram
    NODE|src.sales_order|table
    EDGE|src.sales_order|dw.fact_sale_line|loads
    ```

``parse`` reads it. ``check`` resolves every label to an indexed graph node in scope and marks each edge
*confirmed* when the graph has a short path between the two objects or a load statement reads one to fill
the other, and *unconfirmed* otherwise; the page draws unconfirmed edges dashed. ``from_graph`` builds a
diagram from the graph alone when a diagram was asked for and the answer has none.
"""

from __future__ import annotations

import re
from collections import defaultdict, deque

_BLOCK = re.compile(r"```diagram[^\n]*\n(.*?)```", re.S | re.I)
MAX_NODES = 24
PATH_HOPS = 3
_SKIP_KINDS = {"column", "field", "asset_dictionary", "metric_dictionary", "validation_snapshot", "section", "doc",
               "snapshot_binding", "relationship", "visual"}
_KIND_ALIASES = {"powerbi": "report", "dashboard": "report", "ssis": "package", "etl": "package",
                 "storage": "table", "staging": "table", "source": "table", "destination": "table",
                 "proc": "procedure", "sp": "procedure", "service": "api", "endpoint": "api"}


def _norm(label: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[`\[\]\"']", "", label)).strip().casefold()


def parse(text: str) -> dict | None:
    """The first diagram block of an answer, or None."""
    match = _BLOCK.search(text or "")
    if not match:
        return None
    nodes: dict[str, dict] = {}
    edges = []
    for raw in match[1].splitlines():
        parts = [p.strip() for p in raw.strip().split("|")]
        if parts[0].upper() == "NODE" and len(parts) >= 2 and parts[1]:
            kind = (parts[2] if len(parts) > 2 else "").lower() or "object"
            nodes.setdefault(_norm(parts[1]), {"label": parts[1].strip("` "), "kind": _KIND_ALIASES.get(kind, kind)})
        elif parts[0].upper() == "EDGE" and len(parts) >= 3 and parts[1] and parts[2]:
            for end in parts[1:3]:
                nodes.setdefault(_norm(end), {"label": end.strip("` "), "kind": "object"})
            edges.append({"src": _norm(parts[1]), "dst": _norm(parts[2]),
                          "label": parts[3] if len(parts) > 3 else ""})
    if not edges and len(nodes) < 2:
        return None
    keep = list(nodes)[:MAX_NODES]
    return {"nodes": [{"id": k, **nodes[k]} for k in keep],
            "edges": [e for e in edges if e["src"] in keep and e["dst"] in keep and e["src"] != e["dst"]]}


class _Index:
    """Scoped name lookup and adjacency over the knowledge graph."""

    def __init__(self, graph, sources: set[str] | None):
        g = graph.graph
        self.g = g
        self.names: dict[str, list[str]] = defaultdict(list)
        for nid, d in g.nodes(data=True):
            if d.get("kind") in _SKIP_KINDS or (sources is not None and d.get("source") not in sources):
                continue
            name = d.get("name") or ""
            parts = name.split(".")
            aliases = {name, ".".join(parts[-2:]), parts[-1]}
            if " > " in name:  # report pages: "Report > Page"
                aliases.add(name.split(" > ", 1)[1])
            measure = re.fullmatch(r"\[(.+)\]", name)
            if measure:
                aliases.add(measure[1])
            for alias in aliases:
                if len(alias) >= 3:
                    self.names[_norm(alias)].append(nid)

    def resolve(self, label: str, kind: str) -> str | None:
        found = list(dict.fromkeys(self.names.get(_norm(label), [])))
        if not found:
            return None
        if len(found) > 1:  # prefer the drawn kind, then the full name over a suffix match
            same = [n for n in found if self.g.nodes[n].get("kind") == kind]
            exact = [n for n in (same or found) if _norm(self.g.nodes[n].get("name", "")) == _norm(label)]
            found = exact or same or found
        return found[0] if len(found) == 1 or len({self.g.nodes[n].get("kind") for n in found}) == 1 else None

    def near(self, a: str, b: str) -> bool:
        """A path of at most PATH_HOPS edges in either direction, not through documentation nodes."""
        if a == b:
            return True
        seen, queue = {a}, deque([(a, 0)])
        while queue:
            node, depth = queue.popleft()
            if depth >= PATH_HOPS:
                continue
            for nxt in (*self.g.successors(node), *self.g.predecessors(node)):
                if nxt in seen or self.g.nodes[nxt].get("kind") in {"asset_dictionary", "metric_dictionary", "doc", "section"}:
                    continue
                if nxt == b:
                    return True
                seen.add(nxt)
                queue.append((nxt, depth + 1))
        return False


def statement_lineage(passages) -> dict[str, set[str]]:
    """Written table (schema.table, lower case) -> tables its load statement reads."""
    from eai.connectors.sql import scan

    out: dict[str, set[str]] = defaultdict(set)
    for p in passages:
        if p.kind != "statement" or p.layer != "data" or not re.search(r"\b(?:INSERT|MERGE)\b", p.text, re.I):
            continue
        try:
            found = scan(p.text.split("\n\n", 1)[-1])
        except Exception:  # noqa: BLE001 - an unparsable statement only means fewer confirmations
            continue
        for target in found.writes:
            out[".".join(target.split(".")[-2:]).lower()] |= {".".join(r.split(".")[-2:]).lower() for r in found.reads}
    return out


def check(diagram: dict, graph, sources: set[str] | None, lineage: dict[str, set[str]] | None = None) -> dict:
    index = _Index(graph, sources)
    resolved = {}
    for n in diagram["nodes"]:
        nid = index.resolve(n["label"], n["kind"])
        n["node_id"] = nid
        if nid is not None:
            data = index.g.nodes[nid]
            n["layer"] = data.get("layer")
            if n["kind"] == "object":
                n["kind"] = data.get("kind", "object")
            resolved[n["id"]] = nid
    lineage = lineage or {}
    for e in diagram["edges"]:
        a, b = resolved.get(e["src"]), resolved.get(e["dst"])
        ok = a is not None and b is not None and index.near(a, b)
        if not ok:  # a load statement that reads one object to fill the other
            sa, sb = (".".join(x.split(".")[-2:]).lower() for x in (e["src"], e["dst"]))
            ok = sa in lineage.get(sb, set()) or sb in lineage.get(sa, set())
        e["status"] = "confirmed" if ok else "unconfirmed"
    diagram["confirmed"] = sum(e["status"] == "confirmed" for e in diagram["edges"])
    diagram["origin"] = diagram.get("origin", "answer")
    return diagram


def from_graph(graph, sources: set[str] | None, lineage: dict[str, set[str]], target: str | None = None) -> dict | None:
    """A layered flow from the graph: around one object, or a system's main load and reporting flow."""
    g = graph.graph
    nodes: dict[str, dict] = {}
    edges: list[dict] = []

    def node(nid: str) -> str:
        d = g.nodes[nid]
        name = d.get("name", nid)
        label = ".".join(name.split(".")[-2:]) if d.get("layer") == "data" else name
        nodes.setdefault(nid, {"id": nid, "label": label, "kind": d.get("kind", "object"), "node_id": nid,
                               "layer": d.get("layer")})
        return nid

    def edge(a: str, b: str, label: str) -> None:
        if len(nodes) < MAX_NODES or (a in nodes and b in nodes):
            edges.append({"src": node(a), "dst": node(b), "label": label, "status": "confirmed"})

    in_scope = [n for n, d in g.nodes(data=True) if sources is None or d.get("source") in sources]
    short = {".".join(g.nodes[n].get("name", "").split(".")[-2:]).lower(): n for n in in_scope
             if g.nodes[n].get("kind") in {"table", "view"}}
    if target and target in g:
        node(target)
        for src, _, d in g.in_edges(target, data=True):
            if d.get("type") in {"writes"} and g.nodes[src].get("kind") not in _SKIP_KINDS:
                edge(src, target, "loads")
        for name in sorted(lineage.get(".".join(g.nodes[target].get("name", "").split(".")[-2:]).lower(), []))[:6]:
            if name in short:
                edge(short[name], target, "feeds")
        for _, dst, d in g.out_edges(target, data=True):  # what the object reads: data flows into it
            if d.get("type") in {"reads", "uses", "snapshot_of"} and g.nodes[dst].get("kind") not in _SKIP_KINDS:
                edge(dst, target, "feeds")
        for src, _, d in list(g.in_edges(target, data=True)):  # what reads the object: data flows out
            if d.get("type") in {"reads", "uses", "snapshot_of"} and g.nodes[src].get("kind") not in _SKIP_KINDS:
                edge(target, src, "read by")
    else:
        # The main flow: each loaded table with its sources, then the views and model tables that read it.
        loaded = sorted(((t, srcs) for t, srcs in lineage.items() if t in short and len(srcs) >= 2),
                        key=lambda kv: -len(kv[1]))[:4]
        for t, srcs in loaded:
            tid = short[t]
            for s in sorted(srcs)[:3]:
                if s in short:
                    edge(short[s], tid, "loads")
            for src, _, d in g.in_edges(tid, data=True):
                if d.get("type") == "reads" and g.nodes[src].get("kind") == "view":
                    edge(tid, src, "read by")
                    for bi, _, d2 in g.in_edges(src, data=True):
                        if d2.get("type") == "snapshot_of" and g.nodes[bi].get("layer") == "bi":
                            edge(src, bi, "imported as")
                    break
    if len(nodes) < 2:
        return None
    return {"nodes": list(nodes.values())[:MAX_NODES], "edges": edges, "origin": "graph",
            "confirmed": len(edges)}


def estate_flow(graph, sources: set[str] | None, lineage: dict[str, set[str]], include_sources: bool = True,
                limit: int = 260) -> dict:
    """A system's whole data flow, left to right: source tables -> loads -> warehouse tables -> views ->
    Power BI model tables -> models -> reports, and dbt sources and seeds -> dbt models. Every edge is an indexed
    graph edge or a parsed load statement."""
    g = graph.graph
    keep_kinds = {"table", "view", "materialized_view", "script", "package", "procedure", "job", "model",
                  "shared_model", "report", "workspace_report", "dbt_source", "dbt_seed", "dbt_model"}
    in_scope = {n for n, d in g.nodes(data=True) if (sources is None or d.get("source") in sources)
                and d.get("kind") in keep_kinds}
    edges: dict[tuple[str, str], str] = {}
    possible: set[tuple[str, str]] = set()  # a dbt ref inside a Jinja condition: it may not run

    def add(a: str, b: str, label: str, confidence: str = "verified") -> None:
        if a in in_scope and b in in_scope and a != b:
            edges.setdefault((a, b), label)
            if confidence == "possible":
                possible.add((a, b))

    short = {".".join(g.nodes[n].get("name", "").split(".")[-2:]).lower(): n for n in in_scope
             if g.nodes[n].get("layer") == "data" and g.nodes[n].get("kind") in {"table", "view"}}
    loaded = set()
    for target, srcs in lineage.items():
        if target in short:
            for s in srcs:
                if s in short:
                    add(short[s], short[target], "loads")
                    loaded.add(short[target])
    for u, v, d in g.edges(data=True):
        kind, ku, kv = d.get("type"), g.nodes[u].get("kind"), g.nodes[v].get("kind")
        if kind == "reads" and ku in {"view", "materialized_view"}:
            add(v, u, "read by")
        elif kind == "reads" and g.nodes[u].get("layer") == "bi" and ku == "table":
            add(v, u, "imported as")
        elif kind == "snapshot_of" and ku == "table" and kv in {"view", "table"}:
            add(v, u, "imported as")
        elif kind == "writes" and ku in {"script", "package", "procedure", "job"} and v not in loaded:
            add(u, v, "writes")
        elif kind == "contains" and ku in {"model", "shared_model"} and kv == "table":
            add(v, u, "in model")
        elif kind == "uses" and ku in {"report", "workspace_report"} and kv in {"model", "shared_model"}:
            add(v, u, "used by")
        elif kind == "reads" and ku == "dbt_model" and kv in {"dbt_model", "dbt_seed", "dbt_source"}:
            add(v, u, "read by", d.get("confidence") or "verified")
    if not include_sources:  # hide raw source tables that only feed loads
        feeding = {a for (a, b), label in edges.items() if label == "loads"}
        consumed = {b for (a, b) in edges}
        edges = {k: v for k, v in edges.items() if not (k[0] in feeding and k[0] not in consumed)}
    degree: dict[str, int] = {}
    for a, b in edges:
        degree[a] = degree.get(a, 0) + 1
        degree[b] = degree.get(b, 0) + 1
    chosen = sorted(degree, key=lambda n: -degree[n])[:limit]
    keep = set(chosen)
    nodes = []
    for nid in chosen:
        d = g.nodes[nid]
        name = d.get("name", nid)
        label = ".".join(name.split(".")[-2:]) if d.get("layer") == "data" else name
        nodes.append({"id": nid, "label": label, "kind": d.get("kind", "object"), "node_id": nid,
                      "layer": d.get("layer")})
    flow_edges = [{"src": a, "dst": b, "label": label, "status": "unconfirmed" if (a, b) in possible else "confirmed"}
                  for (a, b), label in edges.items() if a in keep and b in keep]
    return {"nodes": nodes, "edges": flow_edges, "origin": "graph",
            "confirmed": sum(e["status"] == "confirmed" for e in flow_edges),
            "truncated": len(degree) > limit, "total": len(degree)}


def to_mermaid(diagram: dict) -> str:
    ids = {n["id"]: f"n{i}" for i, n in enumerate(diagram["nodes"])}
    lines = ["flowchart LR"]
    for n in diagram["nodes"]:
        lines.append(f'  {ids[n["id"]]}["{n["label"].replace(chr(34), "")}"]')
    for e in diagram["edges"]:
        arrow = "-->" if e.get("status") != "unconfirmed" else "-.->"
        label = f'|{e["label"]}|' if e.get("label") else ""
        lines.append(f"  {ids[e['src']]} {arrow}{label} {ids[e['dst']]}")
    return "\n".join(lines)
