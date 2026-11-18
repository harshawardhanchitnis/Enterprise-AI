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
    evidence = d.get("passage_id") or next((e.get("evidence") for _, _, e in
        (*g.out_edges(nid, data=True), *g.in_edges(nid, data=True)) if e.get("evidence")), None)
    return {"id": nid, "kind": d.get("kind"), "layer": d.get("layer"), "name": d.get("name"), "path": d.get("path"),
            "source": d.get("source"), "passage_id": d.get("passage_id"), "evidence_id": evidence,
            "evidence_kind": "definition" if d.get("passage_id") and not d.get("props", {}).get("external") else "reference"}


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
            if vd.get("kind") == "visual" and ((vd.get("props") or {}).get("model") == model_name
                                                   or v.startswith(f"bi:visual:{model_name}/")):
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
    qualified: dict[str, str] = {}
    box = settings.sandboxes(built_only=True).get(system)
    if box is not None:
        try:
            db = SandboxDB(box.database, dialect=box.dialect)
            rows_in = {o["name"].lower(): o["rows"] for o in db.objects()}
            qualified = db.qualified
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
        warehouse_sources = set((box.warehouse or {}).get("sources", [])) if box is not None else set()
        if d.get("source") in warehouse_sources:
            # Only explicitly copied warehouse tables have rows. Never match a warehouse
            # definition to an unrelated transactional table with the same bare name.
            physical = qualified.get(".".join(name.lower().split(".")[-2:]))
            rows = rows_in.get(physical.lower()) if physical else None
        else:
            rows = rows_in.get(name.split(".")[-1].lower()) if d.get("source") in copied else None
        out.append({"name": name, "id": n, "kind": d.get("kind"), "source": d.get("source"), "columns": cols,
                    "sample_rows": rows, "used_by": len(readers)})
    return out

_OVERVIEW_KINDS = {
    "workspace", "workspace_report", "shared_model", "report", "model", "package", "job", "schedule",
    "script", "file", "external_endpoint", "data_source", "procedure", "table", "view", "freshness", "metric", "quality_check",
    "runbook", "glossary",
    "endpoint", "class", "interface",
}
_BI_PARTS = {"report", "page", "visual", "table", "column", "measure"}
_PIPELINE_PARTS = {"package", "sequence", "loop", "data_flow", "execute_sql", "job_step"}


def estate_overview(graph, sources: set[str] | None = None, kind: str | None = None, limit: int = 160,
                    group_by: str = "system", workspace: str | None = None,
                    system_groups: dict[str, list[str]] | None = None) -> dict:
    """Group source assets by configured system or by Power BI workspace, including shared model use."""
    g = graph.graph
    workspaces = sorted((n for n, d in g.nodes(data=True) if d["kind"] == "workspace"
                         and (sources is None or d["source"] in sources)), key=lambda n: (g.nodes[n]["name"], n))
    membership: dict[str, set[str]] = defaultdict(set)
    for wid in workspaces:
        seen, queue = set(), deque([wid])
        while queue:
            node = queue.popleft()
            if node in seen:
                continue
            seen.add(node)
            membership[node].add(wid)
            queue.extend(dst for _, dst, e in g.out_edges(node, data=True)
                         if g.nodes[dst]["layer"] == "bi" and e["type"] in {"contains", "using_definition", "uses"})
    source_systems = {source: system for system, names in (system_groups or {}).items() for source in names}
    grouped: dict[str, dict[str, int]] = {}
    labels: dict[str, str] = {}
    members: dict[str, list[str]] = defaultdict(list)
    eligible = []
    for nid, d in g.nodes(data=True):
        source, asset = d["source"], d["kind"]
        if (asset not in _OVERVIEW_KINDS or (sources is not None and source not in sources)
                or (workspace is not None and workspace not in membership[nid])):
            continue
        if group_by == "workspace":
            keys = [workspace] if workspace is not None else sorted(membership[nid])
        else:
            keys = [source_systems.get(source, source)]
        for key in keys or ["unassigned"]:
            labels[key] = g.nodes[key]["name"] if key in workspaces else ("Other systems and data" if key == "unassigned" else key)
            grouped.setdefault(key, {}).setdefault(asset, 0)
            grouped[key][asset] += 1
            if kind is None or asset == kind:
                members[key].append(nid)
        if kind is None or asset == kind:
            eligible.append(nid)
    eligible.sort(key=lambda n: (g.nodes[n]["kind"] not in {"workspace", "report", "workspace_report", "job", "package"},
                                 g.nodes[n]["source"], g.nodes[n]["name"].casefold(), n))
    drawn = set(eligible[:limit])
    return {"center": None, "nodes": [_ref(g, n) for n in eligible[:limit]],
            "edges": [graph._edge(nid, dst, edge) for nid in eligible[:limit]
                      for _, dst, edge in g.out_edges(nid, data=True) if dst in drawn],
            "truncated": len(eligible) > limit, "total": len(eligible), "groups": grouped,
            "group_by": group_by, "group_labels": labels,
            "group_nodes": {key: [n for n in ids if n in drawn] for key, ids in members.items()},
            "workspaces": [{"id": w, "name": g.nodes[w]["name"]} for w in workspaces]}


def affected_reports(graph, assets: list[str]) -> dict:
    """Conservative downstream impact, never a claim that a report's values are already wrong."""
    found, missing, truncated = {}, [], False
    for asset in dict.fromkeys(assets):
        if asset not in graph.graph:
            missing.append(asset)
            continue
        trace = operational_trace(graph, asset, "downstream", depth=20, limit=1000)
        truncated |= trace["truncated"]
        for node in trace["nodes"]:
            if node["kind"] in {"workspace_report", "report"}:
                found[node["id"]] = node
    # Prefer workspace inventory reports to duplicate local report definitions.
    definitions = {dst for nid in found for _, dst, e in graph.graph.out_edges(nid, data=True)
                   if e["type"] == "using_definition" and dst in found}
    return {"reports": sorted((n for key, n in found.items() if key not in definitions), key=lambda n: (n["name"], n["id"])),
            "truncated": truncated, "unresolved_assets": missing, "available": True}


def operational_trace(graph, start: str, direction: str, depth: int = 14, limit: int = 160,
                      sources: set[str] | None = None) -> dict:
    """Follow a report to its inputs and producers, or follow a change to downstream reports.

    Outgoing edges express dependencies. Reverse writes find producers. Structural navigation is
    asymmetric so walking from one visual to its parent does not pull in every sibling visual.
    """
    g = graph.graph
    seen, ordered, paths = {start}, [start], []
    frontier = deque([(start, 0, "root")])
    states = {(start, "root")}
    truncated = False

    def steps(node, arrived):
        layer, kind = g.nodes[node]["layer"], g.nodes[node]["kind"]
        for src, dst, edge in g.out_edges(node, data=True):
            if sources is not None and g.nodes[dst]["source"] not in sources:
                continue
            role = edge["type"]
            if direction == "upstream":
                details = (kind in {"report", "page", "model", "workspace"} or
                           kind in _PIPELINE_PARTS or kind == "script" or (kind == "table" and layer == "bi")
                           or (layer == "doc" and kind == "doc"))
                if role == "contains" and (not details or arrived == "parent"):
                    continue
                if role == "writes" or (role == "runs_step" and arrived == "parent"):
                    continue
                if role == "reads" and arrived.startswith("statement:") and edge.get("evidence") != arrived[10:]:
                    continue
                yield src, dst, edge, dst, "part" if role == "contains" else "input"
            elif role == "writes" and (arrived in {"root", "read"} or (
                    arrived.startswith("read-statement:") and edge.get("evidence") == arrived[15:])):
                yield src, dst, edge, dst, "rows"
        for src, dst, edge in g.in_edges(node, data=True):
            if sources is not None and g.nodes[src]["source"] not in sources:
                continue
            role = edge["type"]
            parent = g.nodes[src]
            if direction == "upstream":
                relevant_container = (layer == "etl" and kind in _PIPELINE_PARTS and parent["layer"] == "etl") or (
                    layer == "data" and kind == "column"
                ) or (layer == "code" and kind == "python_function")
                invoked = role == "calls" and kind in {"package", "procedure"} and parent["kind"] == "job_step"
                if role in {"writes", "runs_step"} or invoked or (role == "contains" and relevant_container):
                    state = "parent" if role in {"contains", "runs_step"} else "producer"
                    if role == "writes" and parent["kind"] == "script" and parent["layer"] == "data" and edge.get("evidence"):
                        state = f"statement:{edge['evidence']}"
                    yield src, dst, edge, src, state
            elif role == "contains":
                if layer == "bi" and kind in _BI_PARTS | {"shared_model", "workspace_report"}:
                    yield src, dst, edge, src, "owner"
            elif role not in {"precedes", "recorded_run", "scheduled_by", "documents", "documented_in", "checks"} and (role != "writes" or arrived != "rows"):
                state = "read" if role in {"reads", "uses", "maps_to"} else "dependent"
                if role == "reads" and parent["kind"] == "script" and parent["layer"] == "data" and edge.get("evidence"):
                    state = f"read-statement:{edge['evidence']}"
                yield src, dst, edge, src, state

    while frontier:
        node, level, arrived = frontier.popleft()
        if level >= depth:
            truncated = truncated or bool(list(steps(node, arrived)))
            continue
        for src, dst, edge, target, state in steps(node, arrived):
            if target == start:
                continue
            if target not in seen:
                if len(ordered) >= limit:
                    truncated = True
                    continue
                seen.add(target)
                ordered.append(target)
            paths.append((src, dst, edge["type"]))
            if (target, state) not in states:
                states.add((target, state))
                frontier.append((target, level + 1, state))

    return {"center": _ref(g, start), "nodes": [_ref(g, n) for n in ordered],
            "edges": [graph._edge(src, dst, g[src][dst][key]) for src, dst, key in dict.fromkeys(paths)],
            "truncated": truncated}
