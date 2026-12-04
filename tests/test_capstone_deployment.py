import json
from pathlib import Path, PurePosixPath
from subprocess import run
from sys import executable

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from eai.agents.state import SpecialistFinding
from eai.api.main import create_app
from eai.config import PROJECT_ROOT, load_settings
from eai.observability import operation
from eai.runtime import build_runtime


def test_team_classifier_overlay_mounts_the_download_at_the_configured_path():
    team = PROJECT_ROOT / "docker" / "team"
    overlay = yaml.safe_load((team / "compose.guard.yaml").read_text(encoding="utf-8"))
    app = overlay["services"]["app"]
    assert set(app) == {"volumes"}
    mount, = app["volumes"]
    settings = load_settings()
    assert settings.guard.enabled and settings.guard.classifier
    assert (team / mount["source"]).resolve() == settings.guard.model_dir
    relative = settings.guard.model_dir.relative_to(PROJECT_ROOT)
    assert PurePosixPath(mount["target"]) == PurePosixPath("/app", relative.as_posix())
    assert mount["type"] == "bind" and mount["read_only"]
    assert mount["bind"]["create_host_path"] is False


def test_metrics_record_api_and_denied_operation(indexed):
    settings, _ = indexed
    with TestClient(create_app(build_runtime(settings, reranker=None, llm=None))) as client:
        assert client.get("/api/auth/config").status_code == 200
        with operation("test_denial") as record:
            record.fail("permission_denied")
        metrics = client.get("/metrics")
        assert metrics.status_code == 200
        assert 'route="/api/auth/config",status="200"' in metrics.text
        assert 'eai_operations_total{kind="test_denial",outcome="error"} 1.0' in metrics.text


def test_specialist_handoff_keeps_json_shape_and_validates_role():
    body = {"step": "p1", "agent": "code_analyst", "goal": "Inspect owners", "text": "Found the schema.",
            "cites": ["S1"], "facts": {"nodes": {}, "impacted": [], "sandbox_used": [], "not_found": []},
            "how": "rules"}
    assert SpecialistFinding.model_validate(body).model_dump() == body
    with pytest.raises(ValidationError):
        SpecialistFinding.model_validate({**body, "agent": "unknown"})


def test_development_gate_threshold_and_incomplete_run(tmp_path):
    def put(path, rows):
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    cases, report = tmp_path/"cases.jsonl", tmp_path/"report.jsonl"
    put(cases, [{"id": "P01", "split": "dev"}, {"id": "P02", "split": "dev"},
                {"id": "H01", "split": "heldout"}])
    rows = [{"id": case, "split": "dev", "model_calls": 1, "served_by": ["test-model"], "passed": passed}
            for case, passed in [("P01", True), ("P02", False)]]
    put(report, rows)
    cmd = [executable, str(Path(__file__).resolve().parents[1]/"scripts/check_development_gate.py"),
           str(cases), str(report), "--model", "test-model", "--minimum"]
    green = run([*cmd, "0.50"], capture_output=True, text=True)
    assert green.returncode == 0 and "1/2 passed" in green.stdout
    red = run([*cmd, "1.00"], capture_output=True, text=True)
    assert red.returncode == 1 and "minimum 2" in red.stdout
    put(report, rows[:1])
    red = run([*cmd, "0.50"], capture_output=True, text=True)
    assert red.returncode == 1 and "Missing: ['P02']" in red.stdout


def test_development_gate_scores_a_second_run_only_as_a_second_chance(tmp_path):
    # Gemini's answers vary between runs on the same code, so CI scores a fresh second run when the first falls
    # below the floor. The gate passes when either complete run meets the floor and fails when both fall short.
    def put(path, outcomes):
        path.write_text("".join(json.dumps({"id": case, "split": "dev", "model_calls": 1, "served_by": ["m"],
                                            "passed": passed}) + "\n" for case, passed in outcomes), encoding="utf-8")

    cases = tmp_path/"cases.jsonl"
    cases.write_text("".join(json.dumps({"id": f"P0{i}", "split": "dev"}) + "\n" for i in range(1, 5)),
                     encoding="utf-8")
    low, high, short = tmp_path/"run1.jsonl", tmp_path/"run2.jsonl", tmp_path/"run3.jsonl"
    put(low, [("P01", True), ("P02", False), ("P03", False), ("P04", False)])
    put(high, [("P01", True), ("P02", True), ("P03", False), ("P04", False)])
    put(short, [("P01", True), ("P02", True)])
    cmd = [executable, str(Path(__file__).resolve().parents[1]/"scripts/check_development_gate.py"), str(cases)]
    flags = ["--model", "m", "--minimum", "0.5"]
    second = run([*cmd, str(low), str(high), *flags], capture_output=True, text=True)
    assert second.returncode == 0 and "Run 1: below the floor. 1/4 passed" in second.stdout
    assert "Development gate passed on run 2 of 2." in second.stdout
    both = run([*cmd, str(low), str(low), *flags], capture_output=True, text=True)
    assert both.returncode == 1 and "All 2 runs fell below the floor." in both.stdout
    incomplete = run([*cmd, str(low), str(short), *flags], capture_output=True, text=True)
    assert incomplete.returncode == 1 and "Missing: ['P03', 'P04']" in incomplete.stdout
    missing = run([*cmd, str(low), str(tmp_path/"absent.jsonl"), *flags], capture_output=True, text=True)
    assert missing.returncode == 1 and "Run file is missing" in missing.stdout
