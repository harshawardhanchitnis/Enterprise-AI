"""Phase 4: the unified map explorer and the audience workspaces, computed from the graph (no model).

  neighbourhood   a node and what it links to, both ways, a hop or two, filtered by layer
  spring_map      endpoint -> handler -> the methods it calls -> repositories -> entities -> tables (Java)
  api_map         the OpenAPI operations with their schemas, and the code endpoint that serves each path
  ai_inventory    this assistant's own prompts, models, agents and tools (AI developers)
  bi_models       Power BI models: tables and what they read, measures with their DAX, visuals and fields
  schema          a system's tables and views: columns, row counts in its sample database, what reads them

Everything here is read from parsed sources; nothing is inferred by a model.
"""

from __future__ import annotations

import re
from collections import defaultdict, deque

from eai.models import STRUCTURAL_EDGES

LAYERS = ("code", "data", "etl", "bi", "api", "doc")


def _ref(g, nid: str) -> dict:
    d = g.nodes[nid]
    return {"id": nid, "kind": d.get("kind"), "layer": d.get("layer"), "name": d.get("name"), "path": d.get("path"),
            "source": d.get("source")}


def neighbourhood(graph, nid: str, depth: int = 1, layers: list[str] | None = None, limit: int = 80,
                  structure: bool = False) -> dict:
    """The node, its neighbours within `depth` hops (edges either way), and the edges between them."""
    g = graph.graph
    if nid not in g:
        return {"center": None, "nodes": [], "edges": [], "truncated": False}
    keep = set(layers or LAYERS)
    seen, order, frontier = {nid}, [nid], deque([(nid, 0)])
    truncated = False
    while frontier:
        cur, d = frontier.popleft()
        if d >= depth:
            continue
        nbrs = [(t, data) for _, t, data in g.out_edges(cur, data=True)] + [(s, data) for s, _, data in g.in_edges(cur, data=True)]
        for other, data in nbrs:
            if other in seen or (not structure and data["type"] in STRUCTURAL_EDGES):
                continue
            if g.nodes[other].get("layer") not in keep:
                continue
            if len(order) >= limit:
                truncated = True
                break
            seen.add(other)
            order.append(other)
            frontier.append((other, d + 1))
    edges = [{"src": s, "dst": t, "type": data["type"], "confidence": data.get("confidence", "verified")}
             for s, t, data in g.edges(data=True) if s in seen and t in seen
             and (structure or data["type"] not in STRUCTURAL_EDGES)]
    return {"center": _ref(g, nid), "nodes": [_ref(g, n) for n in order], "edges": edges, "truncated": truncated}


def spring_map(graph) -> list[dict]:
    """One row per HTTP endpoint: its handler, the project methods it reaches (up to four calls deep),
    the repositories among them, the entities those manage and the tables the entities map to."""
    g = graph.graph
    manages = {s: t for s, t, d in g.edges(data=True) if d["type"] == "manages"}
    maps_to = defaultdict(set)
    for s, t, d in g.edges(data=True):
        if d["type"] == "maps_to" and g.nodes[s].get("kind") == "class":
            maps_to[s].add(t)
    rows = []
    for ep, data in sorted(g.nodes(data=True)):
        if data.get("kind") != "endpoint":
            continue
        handlers = [t for _, t, d in g.out_edges(ep, data=True) if d["type"] == "handled_by"]
        reached, todo = [], deque((h, 0) for h in handlers)
        seen = set(handlers)
        while todo:
            m, d = todo.popleft()
            for _, t, ed in g.out_edges(m, data=True):
                if ed["type"] == "calls" and t not in seen and g.nodes[t].get("kind") == "method" and d < 4:
                    seen.add(t)
                    reached.append(t)
                    todo.append((t, d + 1))
        owner = lambda mid: "code:class:" + mid.split(":", 2)[2].rpartition(".")[0]  # noqa: E731
        repos = sorted({owner(m) for m in reached if owner(m) in manages})
        entities = sorted({manages[r] for r in repos if manages[r] in g})
        tables = sorted({t for e in entities for t in maps_to.get(e, ())})
        rows.append({"endpoint": data.get("name"), "id": ep,
                     "handler": [g.nodes[h].get("name") for h in handlers],
                     "calls": [g.nodes[m].get("name") for m in reached][:12],
                     "repositories": [g.nodes[r].get("name") for r in repos],
                     "entities": [g.nodes[e].get("name") for e in entities],
                     "tables": [g.nodes[t].get("name") for t in tables]})
    return rows


def _path_key(method: str, path: str) -> str:
    path = re.sub(r"^/api(?=/)", "", path)
    return f"{method.upper()} " + re.sub(r"\{[^}]+\}", "{}", path.rstrip("/") or "/")


def api_map(graph) -> list[dict]:
    """OpenAPI operations with the schemas they use, matched to code endpoints by method and path."""
    g = graph.graph
    endpoints = {}
    for _n, d in g.nodes(data=True):
        if d.get("kind") == "endpoint":
            method, _, path = (d.get("name") or "").partition(" ")
            endpoints.setdefault(_path_key(method, path), []).append(d.get("name"))
    rows = []
    for n, d in sorted(g.nodes(data=True)):
        if d.get("kind") != "operation":
            continue
        props = d.get("props") or {}
        method, path = props.get("method", ""), props.get("path", "")
        rows.append({"operation": f"{method} {path}", "operation_id": props.get("operation_id"), "api": props.get("api"),
                     "schemas": sorted(g.nodes[t].get("name") for _, t, e in g.out_edges(n, data=True) if e["type"] == "uses"),
                     "code_endpoints": endpoints.get(_path_key(method, path), []), "id": n})
    return rows


def ai_inventory(settings, prompts_dir) -> dict:
    """This assistant's AI assets: prompt files, the free model chain, agents and the tools each may call."""
    from eai.agents.prompts import load_prompts
    from eai.agents.toolbox import ROLE_TOOLS, WRITE_TOOLS
    from eai.mcp.servers import SERVERS

    prompts = []
    for name, p in sorted(load_prompts(prompts_dir).items()):
        first = p.role.split(".")[0].strip()
        prompts.append({"id": p.id, "version": p.version, "file": f"prompts/agents/{name}.yaml", "role": first[:160],
                        "constraints": len(p.constraints), "examples": len(p.examples)})
    llm = settings.llm
    return {"prompts": prompts,
            "models": {"provider": llm.provider, "chain": list(llm.models), "temperature": llm.temperature,
                       "max_tokens": llm.max_tokens, "free_only": True},
            "agents": [{"agent": role, "tools": list(tools), "writes": sorted(set(tools) & WRITE_TOOLS)}
                       for role, tools in ROLE_TOOLS.items()],
            "mcp_servers": list(SERVERS)}


def bi_models(graph, lookup=None) -> list[dict]:
    """Power BI models: each table with what it reads, measures with their DAX, visuals with their fields."""
    g = graph.graph
    out = []
    for m, md in sorted(g.nodes(data=True)):
        if md.get("kind") != "model" or md.get("layer") != "bi":
            continue
        tables, measures = [], []
        for _, t, e in g.out_edges(m, data=True):
            if e["type"] != "contains" or g.nodes[t].get("kind") != "table":
                continue
            reads = sorted({g.nodes[x].get("name") for _, x, ed in g.out_edges(t, data=True)
                            if ed["type"] == "reads" and g.nodes[x].get("kind") in ("table", "view")})
            cols = [g.nodes[c].get("name") for _, c, ed in g.out_edges(t, data=True)
                    if ed["type"] == "contains" and g.nodes[c].get("kind") == "column"]
            tables.append({"table": g.nodes[t].get("name"), "id": t, "reads": reads, "columns": len(cols)})
            for _, x, ed in g.out_edges(t, data=True):
                if ed["type"] == "contains" and g.nodes[x].get("kind") == "measure":
                    dax = ""
                    pid = g.nodes[x].get("passage_id")
                    passage = lookup(pid) if (lookup and pid) else None
                    if passage is not None and "DAX:\n" in passage.text:
                        dax = passage.text.split("DAX:\n", 1)[1].strip()[:600]
                    uses = sorted({g.nodes[u].get("name") for _, u, ed2 in g.out_edges(x, data=True) if ed2["type"] == "uses"})
                    measures.append({"measure": g.nodes[x].get("name"), "table": g.nodes[t].get("name"), "id": x,
                                     "dax": dax, "uses": uses})
        model_name = md.get("name")
        visuals = []
        for v, vd in sorted(g.nodes(data=True)):
            if vd.get("kind") == "visual" and v.startswith(f"bi:visual:{model_name}/"):
                fields = sorted({g.nodes[u].get("name") for _, u, ed in g.out_edges(v, data=True) if ed["type"] == "uses"})
                visuals.append({"visual": vd.get("name"), "id": v, "fields": fields})
        out.append({"model": model_name, "id": m, "tables": tables, "measures": measures, "visuals": visuals})
    return out


def schema(settings, graph, system: str) -> list[dict]:
    """A system's tables and views: columns, rows in its sample database (if it has one), and readers."""
    from eai.sandbox import SandboxDB, SandboxError

    g = graph.graph
    sources = set(settings.systems().get(system, []))
    rows_in: dict[str, int] = {}
    box = settings.sandboxes(built_only=True).get(system)
    if box is not None:
        try:
            rows_in = {o["name"].lower(): o["rows"] for o in SandboxDB(box.database, dialect=box.dialect).objects()}
        except SandboxError:
            rows_in = {}
    out = []
    copied = set(box.sources) if box is not None and box.sources else sources  # what the sample database copies
    for n, d in sorted(g.nodes(data=True)):
        if d.get("layer") != "data" or d.get("kind") not in ("table", "view") or d.get("source") not in sources:
            continue
        readers = [s for s, _, e in g.in_edges(n, data=True) if e["type"] not in STRUCTURAL_EDGES]
        name = d.get("name") or ""
        cols = [g.nodes[c].get("name", "").split(".")[-1] for _, c, e in g.out_edges(n, data=True) if e["type"] == "contains"]
        rows = rows_in.get(name.split(".")[-1]) if d.get("source") in copied else None
        out.append({"name": name, "id": n, "kind": d.get("kind"), "source": d.get("source"), "columns": cols,
                    "sample_rows": rows, "used_by": len(readers)})
    return out
