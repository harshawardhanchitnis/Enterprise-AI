"""Compare models on the frozen held-out set v2 (scores nothing again: the rows hold the frozen checker's results).

Arms are report folders written by `eai golden run --arm c2 --split heldout --final`. Only complete runs (all 36
cases) count towards pass rates; incomplete runs are listed separately.
Run: .venv/Scripts/python.exe scripts/compare_models_v2.py [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare_before_after import CASES, mean, runs, side_summary  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ACC = ROOT / "eval" / "reports" / "accuracy"
ARMS = {
    "Qwen 3.5 9B, local (today's code)": ACC / "qwen-now-v2/heldout/c2",
    "Gemini 3.5 Flash-Lite, free": ACC / "gemini-lite-v2/heldout/c2",
    "Nemotron 3 Ultra, free (partial)": ACC / "nemotron-v2/heldout/c2",
    "Qwen 3.5 9B, local (d0a44f8, 17 Nov)": ACC / "after-v2/heldout/c2",
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    args = ap.parse_args()
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]
    n = len(cases)
    kinds = sorted({c["kind"] for c in cases})
    report, per_case = {}, {}
    for name, folder in ARMS.items():
        all_runs = runs(folder) if folder.exists() else []
        full = [rows for rows in all_runs if len(rows) == n]
        partial = [rows for rows in all_runs if 0 < len(rows) < n]
        entry = {"complete_runs": len(full), "incomplete_runs": [len(r) for r in partial]}
        if full:
            entry.update(side_summary(full, kinds))
        if partial:
            rows = [r for rs in partial for r in rs]
            entry["incomplete_passed"] = f"{sum(r['passed'] for r in rows)}/{len(rows)}"
            entry["incomplete_facts"] = mean([r.get("facts") for r in rows])
            entry["served_by"] = sorted({m for r in rows for m in (r.get("served_by") or [])})
        report[name] = entry
        for rows in full:
            for r in rows:
                per_case.setdefault(r["id"], {}).setdefault(name, []).append(bool(r["passed"]))
    for name, e in report.items():
        print(f"\n== {name}")
        for k in ("complete_runs", "passed", "pass_rate", "min", "max", "facts", "cited", "refusal_right", "grounded",
                  "withheld", "partial", "median_seconds", "model_calls_per_case", "incomplete_runs",
                  "incomplete_passed", "incomplete_facts", "served_by", "commits"):
            if k in e:
                print(f"  {k}: {e[k]}")
        if "by_kind" in e:
            print("  by kind:", ", ".join(f"{k} {v}" for k, v in e["by_kind"].items()))
    a, b = "Qwen 3.5 9B, local (today's code)", "Gemini 3.5 Flash-Lite, free"
    print(f"\n== per case: share of runs passed, {a} vs {b}")
    better, worse = [], []
    for cid in sorted(per_case):
        qa, qb = per_case[cid].get(a), per_case[cid].get(b)
        if not qa or not qb:
            continue
        ra, rb = sum(qa) / len(qa), sum(qb) / len(qb)
        if rb > ra:
            better.append(f"{cid} {sum(qa)}/{len(qa)}->{sum(qb)}/{len(qb)}")
        elif rb < ra:
            worse.append(f"{cid} {sum(qa)}/{len(qa)}->{sum(qb)}/{len(qb)}")
    print("  Gemini better:", ", ".join(better) or "none")
    print("  Gemini worse: ", ", ".join(worse) or "none")
    if args.json:
        Path(args.json).write_text(json.dumps({"arms": report, "per_case": per_case}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
