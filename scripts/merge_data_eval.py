"""Merge the batch reports of `eai data-eval` (scripts/run_data_eval_batches.ps1) into one report per runner.

The summary is recomputed with the frozen scorer's own function (eai.eval.data_eval.summarise), so a
merged report reads exactly like a single run's. Usage: python scripts/merge_data_eval.py
"""

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from eai.eval.data_eval import summarise  # noqa: E402

BATCHES = ROOT / "eval" / "reports" / "data-batches"


def merge(runner: str) -> dict | None:
    parts = sorted(BATCHES.glob(f"{runner}-*.json"))
    if not parts:
        return None
    reports = [json.loads(p.read_text(encoding="utf-8")) for p in parts]
    rows = sorted((r for rep in reports for r in rep["rows"]), key=lambda r: r["id"])
    hashes = {rep["cases_sha256"] for rep in reports}
    served = Counter(m for r in rows for m in (r.get("served_by") or []))
    costs = [r.get("reported_cost_total") for r in rows if r.get("reported_cost_total") is not None]
    merged = {
        "runner": runner, "cases_sha256": hashes.pop() if len(hashes) == 1 else sorted(hashes),
        "batches": [p.name for p in parts], "summary": summarise(rows),
        "model_calls": sum(r.get("model_calls") or 0 for r in rows), "served_by": dict(served),
        "reported_cost_total": sum(costs), "calls_without_cost_information": sum(r.get("calls_without_cost_information") or 0 for r in rows),
        "seconds": round(sum(r.get("seconds") or 0 for r in rows), 1),
        "key_usage": [rep.get("key_usage") for rep in reports], "rows": rows,
    }
    out = ROOT / "eval" / "reports" / f"data-{runner}-latest.json"
    out.write_text(json.dumps(merged, indent=2, default=str), encoding="utf-8")
    return merged


if __name__ == "__main__":
    for runner in ("verified", "team"):
        m = merge(runner)
        if m:
            print(runner, json.dumps(m["summary"]), "calls", m["model_calls"], "served", m["served_by"],
                  "cost", m["reported_cost_total"], "no-cost calls", m["calls_without_cost_information"])
