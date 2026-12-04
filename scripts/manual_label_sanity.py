"""Check a browser label export against the saved scores and write a scratch agreement report."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=ROOT / "data" / "qa-labels",
                        help="folder containing human_labels.json and receiving kappa.json (default: data/qa-labels)")
    folder = parser.parse_args().folder

    sys.path.insert(0, str(ROOT / "src"))
    from eai.eval import judge

    saved_scores = ROOT / "eval" / "judge"
    return judge.run_calibration(
        items_path=saved_scores / "items.json",
        label_path=folder / "human_labels.json",
        judge_path=saved_scores / "judge_labels.json",
        report_path=folder / "kappa.json",
    )


if __name__ == "__main__":
    raise SystemExit(main())
