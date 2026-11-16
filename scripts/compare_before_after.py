"""Before/after summary of the accuracy work on the frozen held-out set v2 (three repeats each).

Reads the run files the two runners wrote (eval/reports/accuracy/before-v2 and after-v2), scores nothing
again (the rows hold the frozen checker's results), and prints the comparison table, per kind and per case.
Run: .venv/Scripts/python.exe scripts/compare_before_after.py [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "eval" / "golden" / "heldout-v2.jsonl"


def sides(root: Path) -> dict[str, Path]:
    return {"before": root / "eval/reports/accuracy/before-v2/heldout/c2",
            "after": root / "eval/reports/accuracy/after-v2/heldout/c2"}
WITHHELD = "I cannot answer this reliably"


def runs(folder: Path) -> list[list[dict]]:
    files = sorted(p for p in folder.glob("run*.jsonl") if not p.name.endswith(".errors.jsonl")
                   and p.stem[3:].isdigit())
    return [[json.loads(line) for line in f.read_text(encoding="utf-8").splitlines() if line.strip()] for f in files]


def mean(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.mean(xs), 3) if xs else None


def side_summary(rs: list[list[dict]], kinds: list[str]) -> dict:
    rates = [sum(r["passed"] for r in rows) / len(rows) for rows in rs]
    out = {"runs": len(rs), "answers": [len(rows) for rows in rs], "passed": [sum(r["passed"] for r in rows) for rows in rs],
           "pass_rate": round(statistics.mean(rates), 3), "min": round(min(rates), 3), "max": round(max(rates), 3),
           "facts": mean([r.get("facts") for rows in rs for r in rows]),
           "cited": mean([r.get("cited") for rows in rs for r in rows if r.get("cited") is not None]),
           "refusal_right": mean([r.get("refusal") for rows in rs for r in rows]),
           "grounded": mean([r.get("grounded") for rows in rs for r in rows]),
           "withheld": sum((r.get("text") or "").startswith(WITHHELD) for rows in rs for r in rows),
           "partial": sum(bool(r.get("partial")) for rows in rs for r in rows),
           "seconds_per_case": mean([r.get("seconds") for rows in rs for r in rows]),
           "median_seconds": round(statistics.mean(statistics.median([r["seconds"] for r in rows]) for rows in rs), 1),
           "model_calls_per_case": mean([r.get("model_calls") for rows in rs for r in rows]),
           "commits": sorted({r.get("commit") for rows in rs for r in rows})}
    out["by_kind"] = {k: f"{sum(r['passed'] for rows in rs for r in rows if r['kind'] == k)}/"
                         f"{sum(1 for rows in rs for r in rows if r['kind'] == k)}" for k in kinds}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    ap.add_argument("--root", default=str(ROOT), help="the checkout whose eval/reports holds the runs")
    args = ap.parse_args()
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]
    kinds = list(dict.fromkeys(c["kind"] for c in cases))
    data = {side: runs(folder) for side, folder in sides(Path(args.root)).items() if folder.exists()}
    report = {side: side_summary(rs, kinds) for side, rs in data.items() if rs}
    per_case = {}
    for c in cases:
        per_case[c["id"]] = {side: sum(r["passed"] for rows in rs for r in rows if r["id"] == c["id"])
                             for side, rs in data.items() if rs}
    report["per_case"] = per_case
    for side in ("before", "after"):
        if side in report:
            s = report[side]
            print(f"{side:6}  runs {s['runs']}  passed {s['passed']}  pass rate {s['pass_rate']:.1%} "
                  f"({s['min']:.1%}-{s['max']:.1%})  facts {s['facts']}  cited {s['cited']}  withheld {s['withheld']} "
                  f"partial {s['partial']}  s/case {s['seconds_per_case']}  median {s['median_seconds']}")
            print("        by kind:", s["by_kind"])
    if "before" in report and "after" in report:
        better = [i for i, v in per_case.items() if v["after"] > v["before"]]
        worse = [i for i, v in per_case.items() if v["after"] < v["before"]]
        print(f"cases better after: {len(better)} {better}\ncases worse after: {len(worse)} {worse}")
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
