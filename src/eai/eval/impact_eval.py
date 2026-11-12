"""Signature challenge A: cross-layer change impact, scored against hand-traced ground truth.

The ground truth is eval/impact/cases.jsonl (written by hand from the source files; see
eval/impact/build_cases.py for the method, the granularity and the three levels). Two measurements:

  graph    the dependency graph's impact walk from the changed object (no model): recall of the "must"
           objects and precision over everything reported that is not a "may" object, for every reported
           object and for the "verified" ones only, with recall per layer;
  answer   (optional) the agent team's final answer to the case's question: the share of "must" objects
           it names. Names are matched as text (an object's own name, the title of a Power BI visual, a
           template's file name), so this is a rough measure, reported as such.

Scoring is frozen with the cases: the functions below decide what counts as found, missed or false.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from eai.config import PROJECT_ROOT

CASES = PROJECT_ROOT / "eval" / "impact" / "cases.jsonl"
LAYERS = ("code", "data", "etl", "bi", "api", "doc")


def load_cases(path: Path = CASES, ids: list[str] | None = None) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if not ids or r["id"] in ids]


def file_hash(path: Path = CASES) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()  # same on every checkout


def object_of(graph, nid: str) -> str:
    """The object a node counts as: a column is its table or view (database or Power BI)."""
    g = graph.graph
    if g.nodes.get(nid, {}).get("kind") == "column":
        for s, _, data in g.in_edges(nid, data=True):
            if data.get("type") == "contains":
                return s
    return nid


def layer_of(ref: str) -> str:
    return ref.split(":", 1)[0]


def _metrics(reported: set[str], must: set[str], may: set[str], must_not: set[str]) -> dict:
    tp, fp = reported & must, reported - must - may
    return {"must": len(must), "reported": len(reported), "found": len(tp), "false_positives": len(fp),
            "recall": round(len(tp) / len(must), 3) if must else None,
            "precision": round(len(tp) / (len(tp) + len(fp)), 3) if (tp or fp) else None,
            "must_not_reported": sorted(reported & must_not)}


def score_case(case: dict, items: list[dict], graph) -> dict:
    """items: the impact walk's output ({id, confidence, ...}). Every comparison is case-insensitive."""
    start = case["start"]
    skip = {start.lower(), object_of(graph, start).lower()}
    reported: dict[str, str] = {}
    for i in items:
        obj = object_of(graph, i["id"]).lower()
        if obj in skip:
            continue
        verified = i.get("confidence") == "verified" or reported.get(obj) == "verified"
        reported[obj] = "verified" if verified else "possible"
    must = {x["ref"].lower() for x in case["must"]}
    may = {x["ref"].lower() for x in case.get("may", [])}
    must_not = {x["ref"].lower() for x in case.get("must_not", [])}
    everything = _metrics(set(reported), must, may, must_not)
    verified_only = _metrics({k for k, v in reported.items() if v == "verified"}, must, may, must_not)
    by_layer = {}
    for layer in LAYERS:
        m = {r for r in must if layer_of(r) == layer}
        if m:
            by_layer[layer] = {"must": len(m), "found": len(m & set(reported))}
    return {"id": case["id"], "system": case["system"], "start": start, "all": everything, "verified": verified_only,
            "by_layer": by_layer, "missed": sorted(must - set(reported)),
            "false_positives": sorted(set(reported) - must - may)}


def _summary(rows: list[dict], key: str) -> dict:
    must = sum(r[key]["must"] for r in rows)
    found = sum(r[key]["found"] for r in rows)
    fp = sum(r[key]["false_positives"] for r in rows)
    recalls = [r[key]["recall"] for r in rows if r[key]["recall"] is not None]
    precisions = [r[key]["precision"] for r in rows if r[key]["precision"] is not None]
    return {"recall": round(found / must, 3) if must else None,
            "precision": round(found / (found + fp), 3) if found + fp else None,
            "macro_recall": round(sum(recalls) / len(recalls), 3) if recalls else None,
            "macro_precision": round(sum(precisions) / len(precisions), 3) if precisions else None,
            "found": found, "must": must, "false_positives": fp,
            "must_not_reported": sum(len(r[key]["must_not_reported"]) for r in rows)}


def summarise(rows: list[dict]) -> dict:
    layers: dict[str, dict] = {}
    for r in rows:
        for layer, v in r["by_layer"].items():
            acc = layers.setdefault(layer, {"must": 0, "found": 0})
            acc["must"] += v["must"]
            acc["found"] += v["found"]
    for v in layers.values():
        v["recall"] = round(v["found"] / v["must"], 3)
    return {"cases": len(rows), "all": _summary(rows, "all"), "verified": _summary(rows, "verified"),
            "recall_by_layer": layers}


# ------------------------------------------------------------------ answers (optional)
def aliases(ref: str, graph) -> set[str]:
    """Names an answer may use for an object: its own name, a visual's title, a template's file name."""
    out = set()
    tail = ref.split(":", 2)[-1]
    out.add(re.split(r"[/.]", tail)[-1])
    if ref.startswith("code:"):
        out.add(".".join(tail.split(".")[-2:]))  # Owner.telephone, OwnerController.processFindForm
    node = graph.graph.nodes.get(ref) or next((d for n, d in graph.graph.nodes(data=True) if n.lower() == ref.lower()), None)
    if node:
        name = node.get("name") or ""
        out.add(name)
        out.update(re.findall(r"'([^']+)'", name))  # a Power BI visual's title
    return {a.lower() for a in out if len(a) >= 3}


def answer_recall(case: dict, text: str, graph) -> dict:
    low = (text or "").lower()
    named = [x["ref"] for x in case["must"] if any(a in low for a in aliases(x["ref"], graph))]
    return {"named": len(named), "must": len(case["must"]),
            "recall": round(len(named) / len(case["must"]), 3) if case["must"] else None,
            "missed": sorted({x["ref"] for x in case["must"]} - set(named))}


def run_impact_eval(settings, ids: list[str] | None = None, depth: int = 8, with_answers: bool = False,
                    cases_path: Path = CASES) -> dict:
    from eai.graph import GraphStore

    graph = GraphStore(settings.graph_db_url)
    cases = load_cases(cases_path, ids)
    rows = []
    for c in cases:
        if c["start"] not in graph.graph:
            rows.append({"id": c["id"], "error": f"start node {c['start']} is not in the graph"})
            continue
        t0 = time.perf_counter()
        items = graph.impact(c["start"], depth)
        row = score_case(c, items, graph)
        row["ms"] = int((time.perf_counter() - t0) * 1000)
        rows.append(row)
    report = {"cases_sha256": file_hash(cases_path), "depth": depth, "rows": rows,
              "summary": summarise([r for r in rows if "error" not in r])}
    if with_answers:
        report["answers"] = _run_answers(settings, cases, graph)
    return report


def _run_answers(settings, cases: list[dict], graph) -> dict:
    import asyncio

    from eai.agents import AgentService
    from eai.runtime import build_runtime

    rt = build_runtime(settings)
    out = []

    async def go():
        async with AgentService.open(settings, rt) as svc:
            for c in cases:
                t0 = time.perf_counter()
                state = await svc.run(c["question"], [c["system"]])
                a = state["answer"]
                out.append({"id": c["id"], **answer_recall(c, a["text"], graph), "verified": a["verified"],
                            "model_calls": a["llm"]["model_calls"], "served_by": a["llm"]["served_by"],
                            "reported_cost_total": a["llm"]["reported_cost_total"],
                            "calls_without_cost_information": a["llm"]["calls_without_cost_information"],
                            "seconds": round(time.perf_counter() - t0, 1), "answer": a["text"]})
    try:
        asyncio.run(go())
    finally:
        rt.close()
    named = sum(r["named"] for r in out)
    must = sum(r["must"] for r in out)
    return {"rows": out, "recall": round(named / must, 3) if must else None}
