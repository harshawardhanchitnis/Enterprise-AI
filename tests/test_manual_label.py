"""Test the standalone calibration script without access to installed packages."""

import json
from subprocess import run
from sys import executable

from eai.config import PROJECT_ROOT
from eai.eval import judge

SCRIPT = PROJECT_ROOT / "scripts" / "manual_label_sanity.py"


def run_script(folder):
    return run([executable, "-I", "-S", str(SCRIPT), "--folder", str(folder)],
               cwd=folder, capture_output=True, text=True, timeout=30)


def test_standalone_calibration_scores_a_complete_browser_export(tmp_path):
    page = judge.PAGE.read_text(encoding="utf-8")
    sample_id = page.split('const SAMPLE_ID = "', 1)[1].split('"', 1)[0]
    labels = {
        f"item-{number:02d}": {"correctness": number % 3, "faithfulness": (number + 1) % 3}
        for number in range(1, 31)
    }
    export = {"sample_id": sample_id, "labels": labels}
    (tmp_path / "human_labels.json").write_text(json.dumps(export), encoding="utf-8")

    result = run_script(tmp_path)

    assert result.returncode == 0, result.stderr
    report = json.loads((tmp_path / "kappa.json").read_text(encoding="utf-8"))
    assert report["sample"] == report["human_labelled"] == report["judge_labelled"] == report["items"] == 30
    assert report["correctness"]["human_counts"] == [10, 10, 10]
    assert report["faithfulness"]["human_counts"] == [10, 10, 10]


def test_standalone_calibration_preserves_the_report_for_a_different_sample(tmp_path):
    report_path = tmp_path / "kappa.json"
    report_path.write_text('{"items": 30}', encoding="utf-8")
    export = {"sample_id": "wrong-sample", "labels": {}}
    (tmp_path / "human_labels.json").write_text(json.dumps(export), encoding="utf-8")

    result = run_script(tmp_path)

    assert result.returncode == 2
    assert "belong to a different sample" in result.stdout
    assert report_path.read_text(encoding="utf-8") == '{"items": 30}'
