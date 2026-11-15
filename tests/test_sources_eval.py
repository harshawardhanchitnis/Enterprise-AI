"""New-source runs exercise the current shared evaluator and retain failure evidence."""

from eai.eval import golden_run, sources_eval


def test_new_source_runner_passes_runtime_and_keeps_citations_and_trace(indexed, monkeypatch):
    settings, _ = indexed
    case = {"id": "new-dev", "kind": "code", "split": "dev", "system": "shop",
            "question": "Explain the owner controller", "must_mention": ["OwnerController"],
            "numbers": [], "must_cite": ["OwnerController.java"], "refuse": False}
    monkeypatch.setattr(sources_eval, "load_cases", lambda *args: [case])

    async def answer(svc, runtime, arm, asked):
        assert runtime.settings == settings and asked == case and svc.ctx is not None
        return {"text": "OwnerController handles requests [S1].", "cited_paths": ["OwnerController.java"],
                "cited_text": ["OwnerController handles requests"], "degraded": False, "model_calls": 1,
                "served_by": ["test-model"], "seconds": 0.1, "tools": ["search"]}

    monkeypatch.setattr(golden_run, "answer_case", answer)
    report = sources_eval.run_answers(settings, "sources", "c2")
    assert report["answered"] == 1 and report["rows"][0]["passed"]
    assert report["rows"][0]["cited_text"] and report["rows"][0]["tools"] == ["search"]


def test_new_source_runner_keeps_unavailable_models_unscored(indexed, monkeypatch):
    settings, _ = indexed
    monkeypatch.setattr(sources_eval, "load_cases", lambda *args: [
        {"id": "unavailable", "kind": "code", "split": "dev"}])

    async def answer(*args):
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(golden_run, "answer_case", answer)
    report = sources_eval.run_answers(settings, "sources", "c2")
    assert report["answered"] == 0 and report["summary"] is None
    assert report["rows"][0]["answered"] is False and "model unavailable" in report["rows"][0]["why"]
