"""Fail CI when the fixed development runs are incomplete or all drop below their checked pass rate."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path


def check_run(cases, rows, minimum: float, model: str) -> tuple[bool, str]:
    expected = {case["id"] for case in cases if case["split"] == "dev"}
    if not expected:
        return False, "No development cases found."
    actual = {row["id"] for row in rows}
    missing, unexpected = expected - actual, actual - expected
    if missing or unexpected or len(actual) != len(rows):
        return False, (f"Incomplete or invalid run. Missing: {sorted(missing)}. "
                       f"Unexpected: {sorted(unexpected)}. Duplicates: {len(rows) - len(actual)}.")
    if any(row.get("split") != "dev" or row.get("served_by") != [model] or row.get("model_calls", 0) < 1
           or type(row.get("passed")) is not bool for row in rows):
        return False, "Every case must have a scored development answer from the pinned model."
    passes = sum(row["passed"] for row in rows)
    target = math.ceil(minimum * len(expected))
    failures = sorted(row["id"] for row in rows if not row["passed"])
    return passes >= target, f"{passes}/{len(expected)} passed, minimum {target}. Failed cases: {failures}."


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    # The model's answers vary between runs (5, 4 and 6 of 20 on the same code in CI), so CI scores a second,
    # fresh run only when the first falls below the floor. The gate passes when one complete run meets the floor
    # and fails when every run given falls short; a real regression fails both.
    parser.add_argument("runs", type=Path, nargs="+", help="run files, in the order they were scored")
    parser.add_argument("--minimum", required=True, type=float)
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    if not 0 < args.minimum <= 1:
        parser.error("--minimum must be above 0 and at most 1")

    def read(path: Path):
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    cases, verdicts = read(args.cases), []
    for path in args.runs:
        verdicts.append(check_run(cases, read(path), args.minimum, args.model) if path.is_file()
                        else (False, f"Run file is missing ({path})."))
    if len(verdicts) == 1:
        passed, reason = verdicts[0]
        print(f"Development gate {'passed' if passed else 'failed'}. {reason}")
        return 0 if passed else 1
    for number, (passed, reason) in enumerate(verdicts, start=1):
        print(f"Run {number}: {'met the floor' if passed else 'below the floor'}. {reason}")
    met = [number for number, (passed, _) in enumerate(verdicts, start=1) if passed]
    print(f"Development gate passed on run {met[0]} of {len(verdicts)}." if met
          else f"Development gate failed. All {len(verdicts)} runs fell below the floor.")
    return 0 if met else 1


if __name__ == "__main__":
    raise SystemExit(main())
