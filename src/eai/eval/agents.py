"""C1 (one agent) against C2 (the team) on the same questions, with the same free model chain.

Per answer: how many expected facts it states (names and numbers checked by hand against the graph and
the sample database), whether every citation is valid, citation coverage, whether the verifier passed,
contradictions found and replans, tool and model calls, seconds, and what the model calls reported they
cost (OpenRouter reports a cost; Gemini reports none, which is recorded rather than assumed to be zero).
"""

from __future__ import annotations

import json
import time
from pathlib import Path


def load_questions(path: Path, ids: list[str] | None = None) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if not ids or r["id"] in ids]


def expected_found(text: str, expect: list[str]) -> float:
    low = text.lower()
    return round(sum(e.lower() in low for e in expect) / len(expect), 3) if expect else 0.0


async def compare(service, questions: list[dict], configs: tuple[str, ...] = ("C1", "C2")) -> dict:
    from eai.agents.baseline import run_single_agent

    results = []
    for q in questions:
        systems = [q["system"]] if q.get("system") else None
        if "C1" in configs:
            r = await run_single_agent(service.ctx, q["question"], systems)
            results.append({"id": q["id"], "config": "C1", "expected_found": expected_found(r["text"], q["expect"]),
                            "citations_valid": r["citations"]["valid"], "coverage": r["citations"]["coverage"],
                            "verified": r["verified"], "contradictions": None, "replans": None,
                            "tool_calls": r["tool_calls"], "model_calls": r["llm"]["model_calls"],
                            "served_by": r["llm"]["served_by"], "reported_cost_total": r["llm"]["reported_cost_total"],
                            "calls_without_cost_information": r["llm"]["calls_without_cost_information"],
                            "seconds": r["seconds"], "how": r["how"], "answer": r["text"]})
        if "C2" in configs:
            t0 = time.perf_counter()
            state = await service.run(q["question"], systems)
            a = state["answer"]
            kinds = [c["kind"] for c in a["contradictions"]]
            results.append({"id": q["id"], "config": "C2", "expected_found": expected_found(a["text"], q["expect"]),
                            "citations_valid": a["citations"].get("valid"), "coverage": a["citations"].get("coverage"),
                            "verified": a["verified"], "contradictions": kinds, "replans": a["replans"],
                            "expected_contradiction_found": (q["expect_contradiction"] in kinds)
                            if q.get("expect_contradiction") else None,
                            "tool_calls": a["tool_calls"], "model_calls": a["llm"]["model_calls"],
                            "served_by": a["llm"]["served_by"], "reported_cost_total": a["llm"]["reported_cost_total"],
                            "calls_without_cost_information": a["llm"]["calls_without_cost_information"],
                            "seconds": round(time.perf_counter() - t0, 1), "plan_source": a["plan_source"],
                            "thread_id": state.get("thread_id"), "trace": state.get("trace"), "answer": a["text"]})
    summary = {}
    for cfg in configs:
        rows = [r for r in results if r["config"] == cfg]
        if rows:
            summary[cfg] = {k: round(sum(float(r[k] or 0) for r in rows) / len(rows), 3)
                            for k in ("expected_found", "coverage", "tool_calls", "model_calls", "seconds")}
            summary[cfg]["citations_valid"] = f"{sum(bool(r['citations_valid']) for r in rows)}/{len(rows)}"
            summary[cfg]["verified"] = f"{sum(bool(r['verified']) for r in rows)}/{len(rows)}"
    return {"questions": [q["id"] for q in questions], "summary": summary, "results": results}
