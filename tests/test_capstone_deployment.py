import json
from pathlib import Path
from subprocess import run
from sys import executable

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from eai.agents.state import SpecialistFinding
from eai.api.main import create_app
from eai.observability import operation
from eai.runtime import build_runtime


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
