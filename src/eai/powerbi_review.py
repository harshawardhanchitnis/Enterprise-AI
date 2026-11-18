"""Check indexed Power BI definitions with source locations and explicit coverage."""

from __future__ import annotations

import re
from itertools import islice

import networkx as nx

from eai.answer.feature_reply import FeatureReply
from eai.connectors.snapshots import compare_export
from eai.powerbi_dax import phrase


def model_choices(runtime, systems=None) -> list[tuple[str, str]]:
    return sorted({
        (system, p["model"])
        for system, names in runtime.settings.systems().items() if not systems or system in systems
        for _, n in runtime.graph.graph.nodes(data=True)
        if n.get("layer") == "bi" and n.get("kind") == "table" and n.get("source") in names
        and (p := n.get("props") or {}).get("model")
    })


def location(runtime, node: dict, evidence: str | None = None, line: int | None = None) -> dict:
    evidence = evidence or node.get("passage_id")
    p = runtime.store.by_id.get(evidence)
    return {"source": node.get("source") or (p.source if p else None),
            "file": node.get("path") or (p.path if p else None),
            "line": line or (node.get("props") or {}).get("line") or (p.start_line or None if p else None),
            "evidence": evidence}


def relationship_check(runtime, model_nodes: dict, back: list[dict]) -> list[dict]:
    graph = runtime.graph.graph
    found = []
    directed = nx.DiGraph()
    for src, dst, e in graph.edges(data=True):
        if e["type"] != "relates_to" or src not in model_nodes or dst not in model_nodes:
            continue
        a, b = model_nodes[src], model_nodes[dst]
        p, loc = e.get("props") or {}, location(runtime, {}, e.get("evidence"))
        ac, bc = p.get("from_cardinality", "unknown"), p.get("to_cardinality", "unknown")
        direction = p.get("cross_filter", "unknown")
        active = bool(p.get("active"))
        one, two = a["props"]["table"], b["props"]["table"]
        both = direction.casefold() in {"both", "bothdirections", "bidirectional"}
        single = direction.casefold() in {"onedirection", "single"}
        start, stop = (one, two) if ac == "one" and bc == "many" else (two, one)
        filters = (f"{two} ↔ {one}" if both else f"{start} → {stop}" if single else "unknown") if active else "inactive"
        row = {"from": a["name"], "to": b["name"], "cardinality": f"{ac}-to-{bc}", "filter": filters,
               "active": active, **loc}
        found.append(row)
        if active and (both or single):
            directed.add_edge(start, stop, location=loc)
            if both:
                directed.add_edge(stop, start, location=loc)
        for rule, flag, message in [
            ("inactive_relationship", not active, "This relationship is inactive."),
            ("bidirectional_relationship", both, "Filters can travel in both directions."),
            ("many_to_many", ac == bc == "many", "Both ends can repeat the relationship key."),
            ("relationship_metadata", "unknown" in {ac, bc, direction}, "Cardinality or filter direction is unavailable."),
        ]:
            if flag:
                back.append({"rule": rule, "object": f"{a['name']} → {b['name']}", "message": message, **loc})
    for a in sorted(directed.nodes):
        for b in sorted(nx.descendants(directed, a)):
            paths = list(islice(nx.shortest_simple_paths(directed, a, b), 2))
            if len(paths) < 2:
                continue
            sample = [" → ".join(path) for path in paths]
            loc = directed.edges[paths[0][0], paths[0][1]]["location"]
            back.append({"rule": "ambiguous_filter_paths", "object": f"{a} → {b}",
                         "message": "More than one active filter route: " + " and ".join(sample) + ".", **loc})
    return found


def indexed_source(logical: str, assets: set[str]) -> bool:
    logical = logical.casefold()
    if logical in assets:
        return True
    if logical.startswith("public.") and logical.removeprefix("public.") in assets:
        return True
    parts = logical.split(".")
    return len(parts) == 2 and sum(a.endswith("." + logical) for a in assets) == 1


def review_model(runtime, system: str, name: str) -> dict:
    allowed = set(runtime.settings.systems()[system])
    g = runtime.graph.graph
    nodes = {nid: n for nid, n in g.nodes(data=True) if n.get("layer") == "bi" and n.get("source") in allowed
             and (n.get("props") or {}).get("model", "").casefold() == name.casefold()}
    tables = {nid: n for nid, n in nodes.items() if n["kind"] == "table"}
    if not tables:
        raise ValueError("The selected model has no indexed semantic tables.")
    name = next(iter(tables.values()))["props"]["model"]
    findings: list[dict] = []
    relationships = relationship_check(runtime, nodes, findings)
    all_sql = {n["name"].casefold() for _, n in g.nodes(data=True)
               if n.get("source") in allowed and n.get("layer") == "data" and n["kind"] in {"table", "view"}}
    usage = []
    fields = {}
    for nid, node in nodes.items():
        kind = node["kind"]
        if kind not in {"measure", "column"}:
            continue
        p = node["props"]
        label = p.get("measure" if kind == "measure" else "column")
        if not label:
            continue
        fields[(kind, p["table"].casefold(), label.casefold())] = nid
        used = {src: n["name"] for src, _, edge in g.in_edges(nid, data=True)
                if edge["type"] == "uses" and (n := nodes.get(src)) and n["kind"] in {"measure", "visual"}}
        loc = location(runtime, node)
        row = {"kind": kind, "name": label, "table": p["table"], "used_by": sorted(used.values()),
               "format": p.get("format"), "format_known": p.get("format_known", False), **loc}
        usage.append(row)
        if kind == "measure" and row["format_known"] and not row["format"]:
            findings.append({"rule": "missing_format", "object": node["name"], "message": "No format string is defined.", **loc})
        if not used:
            findings.append({"rule": f"unused_{kind}", "object": node["name"],
                             "message": "No indexed visual or measure references this field.", **loc})

    visuals = []
    for node in nodes.values():
        if node["kind"] != "visual":
            continue
        p = node["props"]
        refs = []
        for kind, entity, label in p.get("refs", []):
            field_kind = "measure" if kind == "Measure" else "column"
            key = (field_kind, entity.casefold(), label.casefold())
            matched = key in fields
            if not entity and field_kind == "measure":
                matched = sum(k[0] == field_kind and k[2] == label.casefold() for k in fields) == 1
            loc = location(runtime, node, line=p.get("field_lines", {}).get(label))
            refs.append({"field": f"{entity}[{label}]", "resolved": matched, **loc})
            if not matched:
                findings.append({"rule": "missing_visual_field", "object": node["name"],
                                 "message": f"The visual references an unresolved field {entity}[{label}].", **loc})
        visuals.append({"name": node["name"], "fields": refs, **location(runtime, node)})

    sources = []
    snapshots = []
    for nid, node in tables.items():
        p, loc = node["props"], location(runtime, node)
        if (node["name"].casefold() in {"date", "dates", "calendar", "dimdate", "dim_date", "date table"}
                and p.get("date_marked") is False):
            findings.append({"rule": "unmarked_date_table", "object": node["name"],
                             "message": "The date table has no explicit date-table marker.", **loc})
        readers = [(g.nodes[t]["name"], edge) for _, t, edge in g.out_edges(nid, data=True)
                   if edge["type"] == "snapshot_of" and g.nodes[t]["kind"] in {"table", "view"}]
        bindings = {r: indexed_source(r, all_sql) for r in p.get("sources", [])}
        bindings.update({r: True for r, _ in readers})
        for relation, exists in bindings.items():
            if not exists:
                findings.append({"rule": "unindexed_sql_source", "object": node["name"],
                                 "message": f"The source {relation} has no matching indexed table or view.", **loc})
        sources.append({"table": node["name"], "relations": bindings, **loc})
        if readers:
            try:
                result = {**loc, **compare_export(runtime, nid)}
                if result["status"] == "mismatch":
                    findings.append({"rule": "snapshot_export_mismatch", "object": node["name"],
                                     "message": f"The embedded rows differ from {result['export']}.",
                                     **{k: result[k] for k in ("source", "file", "line", "evidence")}})
            except (OSError, ValueError) as exc:
                result = {**loc, "status": "unverified", "reason": str(exc)}
                findings.append({"rule": "snapshot_export_unverified", "object": node["name"],
                                 "message": str(exc), **loc})
            snapshots.append({"table": node["name"], **result})
    return {"system": system, "model": name, "relationships": relationships, "sources": sources, "findings": findings,
            "snapshots": snapshots, "visuals": visuals, "fields": usage}


def model_for_question(runtime, question: str, systems) -> tuple[str, str] | None:
    choices = model_choices(runtime, systems)
    named = [c for c in choices if re.search(phrase(c[1]), question, re.I)]
    usable = named or choices
    return usable[0] if len(usable) == 1 else None


def location_text(record: dict) -> str:
    return f"`{record['file']}{':' + str(record['line']) if record.get('line') else ''}`" if record.get("file") else "source unavailable"


# Only an explicit request for a model review takes the question: "check which views the model imports" or
# "what does the model contain" are ordinary questions for the answer service.
_REVIEW_REQUEST = re.compile(
    r"\bmodel (?:review|audit|health[- ]?check)\b"
    r"|\b(?:review|audit|inspect|check|health[- ]?check)\s+(?!which\b|what\b|whether\b|how\b|if\b|that\b|where\b)"
    r"(?:the\s+|a\s+|its\s+|this\s+)?(?:\S+\s+){0,3}?"
    r"(?:power\s*bi\s+|semantic\s+|data\s+)?model\b"
    r"(?!\s+(?:snapshots?|tables?|columns?|measures?|files?|definitions?|imports?|exports?)\b)"
    r"|\b(?:review|audit|inspect|check)\s+(?:the\s+|its\s+)?relationships?\b"
    r"|\bbest[- ]practices?\b.*\bmodel\b|\bmodel\b.*\bbest[- ]practices?\b"
    r"|\b(?:issues|problems|findings|warnings|smells)\s+(?:in|with|for)\s+(?:the\s+)?(?:\S+\s+){0,3}?model\b"
    r"|\b(?:unused|unreferenced)\s+(?:columns|measures|fields)\b|\bmissing\s+(?:format strings?|fields?)\b"
    r"|\bdate[- ]table\s+(?:check|marker|marked)\b", re.I)


def is_review_request(question: str) -> bool:
    return bool(_REVIEW_REQUEST.search(question))


def review_chat(runtime, question: str, systems: list[str] | None) -> FeatureReply | None:
    if not is_review_request(question):
        return None
    picked = model_for_question(runtime, question, systems)
    if not picked:
        return None
    result = review_model(runtime, *picked)
    evidence = {}

    def cite(o: dict) -> str:
        pid = o.get("evidence")
        handle = evidence.setdefault(pid, f"S{len(evidence) + 1}") if pid else ""
        return f" · {location_text(o)}" + (f" [{handle}]" if handle else "")

    name = result["model"]
    text = [f"### Power BI model review · {name}"]
    relationships = result["relationships"]
    if relationships:
        text.append(f"\n**Relationships ({len(relationships)})**")
        for r in relationships:
            state = "active" if r["active"] else "inactive"
            text.append(f"- `{r['from']}` to `{r['to']}` · {r['cardinality']}, {state}, filters {r['filter']}{cite(r)}")
    else:
        text.append("The model has no indexed explicit relationships.")
    for rec in result["fields"]:
        if rec["kind"] == "measure" and re.search(phrase(rec["name"]), question, re.I):
            usage = ", ".join(rec["used_by"]) if rec["used_by"] else "no indexed visual or measure uses it"
            fmt = rec["format"] or ("missing" if rec["format_known"] else "unavailable in the index")
            text.append(f"- `{rec['table']}[{rec['name']}]` · {usage} · format `{fmt}`{cite(rec)}")
            for v in result["visuals"]:
                for f in v["fields"]:
                    if f["field"].endswith(f"[{rec['name']}]"):
                        state = "resolved" if f["resolved"] else "unresolved"
                        text.append(f"- {v['name']} · field {state}{cite(f)}")
    text.append("\n**SQL sources**")
    for row in result["sources"]:
        bound = ", ".join(f"`{r}` ({'indexed' if exists else 'unresolved'})" for r, exists in row["relations"].items())
        text.append(f"- `{row['table']}` · {bound or 'no source binding parsed'}{cite(row)}")
    if result["snapshots"]:
        text.append("\n**Snapshot checks**")
        for s in result["snapshots"]:
            note = s.get("reason") or f"{s['embedded_rows']} embedded rows and {s['exported_rows']} export rows"
            text.append(f"- `{s['table']}` · {s['status']} · {note}{cite(s)}")
    flagged = [x for x in result["findings"] if not x["rule"].startswith("unused_")]
    unused = [x for x in result["findings"] if x["rule"].startswith("unused_")]
    text.append(f"\n**Findings ({len(result['findings'])})**")
    for item in flagged + unused[:8]:
        text.append(f"- `{item['object']}` · {item['message']}{cite(item)}")
    if len(unused) > 8:
        text.append(f"\nThe model review tab has the remaining {len(unused) - 8} unused-field findings.")
    return FeatureReply("\n".join(text), "powerbi_model_review", list(evidence))

