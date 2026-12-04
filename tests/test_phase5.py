"""Phase 5: the judge's agreement measure, the calibration sample and page, experiment reports, Reflexion."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from eai.cli import cmd_judge
from eai.config import PROJECT_ROOT
from eai.eval import golden_run, judge, reflexion


def test_cohen_kappa_matches_hand_worked_values():
    assert judge.cohen_kappa([0, 1, 2, 2], [0, 1, 2, 2]) == 1.0
    # 2 categories used, 50 % agreement expected by chance, 75 % observed: kappa 0.5
    assert judge.cohen_kappa([0, 0, 2, 2], [0, 2, 2, 2], categories=(0, 2)) == 0.5
    # a near miss (2 against 1) costs half of a full miss (2 against 0) when weighted
    near = judge.cohen_kappa([0, 0, 2, 2], [0, 0, 2, 1], weighted=True)
    far = judge.cohen_kappa([0, 0, 2, 2], [0, 0, 2, 0], weighted=True)
    assert near > far
    assert judge.cohen_kappa([2, 2, 2], [2, 2, 2]) is None  # one category only: undefined, not 1.0
    assert judge.cohen_kappa([], []) is None
    with pytest.raises(ValueError):
        judge.cohen_kappa([1], [1, 2])


def test_agreement_uses_only_items_both_labelled():
    human = {"a": {"correctness": 2, "faithfulness": 2}, "b": {"correctness": 0, "faithfulness": 1},
             "c": {"correctness": 1, "faithfulness": 0}}
    judged = {"a": {"correctness": 2, "faithfulness": 2}, "b": {"correctness": 0, "faithfulness": 0}}
    out = judge.agreement(human, judged)
    assert out["items"] == 2 and out["correctness"]["kappa"] == 1.0 and out["faithfulness"]["exact_agreement"] == 0.5


def test_judge_reply_parsing_and_the_other_family_rule():
    assert judge.parse_scores('Sure: {"correctness": 2, "faithfulness": 1, "why": "ok"}')["faithfulness"] == 1
    assert judge.parse_scores('{"correctness": 3, "faithfulness": 1}') is None
    assert judge.parse_scores("no json") is None

    class S:
        class llm:
            models = ["openrouter:nvidia/x:free", "gemini:gemini-3.6-flash", "openrouter:openrouter/free"]

    assert judge.judge_entry(S, ["gemini-3.6-flash"]) == "openrouter:nvidia/x:free"
    assert judge.judge_entry(S, ["nvidia/x:free"]) == "gemini:gemini-3.6-flash"


def _items(n=12):
    return [{"key": f"P{i:02d}:{arm}:run1", "id": f"P{i:02d}", "arm": arm, "kind": "code" if i % 2 else "data",
             "question": f"q{i}", "reference": "r", "text": f"answer </script> {i}", "cited_paths": ["a.java"],
             "cited_text": ["evidence"], "served_by": ["gemini-3.6-flash"]} for i in range(n) for arm in ("c1", "c2")]


def test_sample_is_fixed_and_spread_and_the_page_hides_the_arm(tmp_path):
    items = _items()
    picked = judge.sample_items(items, 8)
    assert picked == judge.sample_items(items, 8) and len(picked) == 8
    assert {(i["kind"], i["arm"]) for i in picked} == {("code", "c1"), ("code", "c2"), ("data", "c1"), ("data", "c2")}
    page = judge.write_page(picked, tmp_path / "label.html").read_text(encoding="utf-8")
    assert "item-01" in page and ":c1:" not in page and ":c2:" not in page and "gemini" not in page
    assert "answer </script>" not in page  # an answer cannot close the page's script
    labels = {f"item-{n + 1:02d}": {"correctness": 2, "faithfulness": n % 3} for n in range(8)}
    labels["item-08"] = {"correctness": 2}  # incomplete: left out
    (tmp_path / "h.json").write_text(json.dumps(labels), encoding="utf-8")
    human = judge.human_labels(picked, tmp_path / "h.json")
    assert len(human) == 7 and human[picked[1]["key"]] == {"correctness": 2, "faithfulness": 1}


def test_current_label_export_checks_sample_order_and_requires_all_scores(tmp_path):
    items = _items(1)
    items[0]["question"] = "What does __SAMPLE_ID__ mean?"
    page = judge.write_page(items, tmp_path / "label.html").read_text(encoding="utf-8")
    assert "What does __SAMPLE_ID__ mean?" in page
    assert "JSON.stringify({sample_id: SAMPLE_ID, labels: out}" in page
    sample_id = page.split('const SAMPLE_ID = "', 1)[1].split('"', 1)[0]
    scores = {"item-01": {"correctness": 0, "faithfulness": 1}, "item-02": {"correctness": 1, "faithfulness": 2}}
    path = tmp_path / "human_labels.json"
    path.write_text(json.dumps({"sample_id": sample_id, "labels": scores}), encoding="utf-8")
    assert judge.human_labels(items, path) == {item["key"]: score for item, score in zip(items, scores.values(), strict=True)}
    with pytest.raises(ValueError, match="different sample"):
        judge.human_labels(items[::-1], path)
    with pytest.raises(ValueError, match="different sample"):
        judge.human_labels([{**items[0], "reference": "new reference"}, items[1]], path)
    del scores["item-02"]["faithfulness"]
    path.write_text(json.dumps({"sample_id": sample_id, "labels": scores}), encoding="utf-8")
    with pytest.raises(ValueError, match="scores for 1 of 2"):
        judge.human_labels(items, path)


@pytest.mark.parametrize(("body", "message"), [
    ([], "JSON object"),
    ({"item-09": {"correctness": 0, "faithfulness": 2}}, "Unknown item numbers"),
    ({"item-01": 0}, "score object"),
    ({"item-01": {"correctness": True, "faithfulness": 2}}, "correctness must be the integer"),
    ({"item-01": {"correctness": 0, "faithfulness": 1.0}}, "faithfulness must be the integer"),
    ({"item-01": {"correctness": 3, "faithfulness": 1}}, "correctness must be the integer"),
])
def test_human_label_import_rejects_malformed_scores(tmp_path, body, message):
    path = tmp_path / "human_labels.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        judge.human_labels(_items(1), path)


def test_frozen_label_page_matches_current_generator(tmp_path):
    folder = PROJECT_ROOT / "eval" / "judge"
    items = json.loads((folder / "items.json").read_text(encoding="utf-8"))
    assert judge.write_page(items, tmp_path / "label.html").read_bytes() == (folder / "label.html").read_bytes()


def test_kappa_command_only_replaces_report_when_there_are_matching_scores(tmp_path, monkeypatch, capsys):
    items = _items(1)
    label_path = tmp_path / "human_labels.json"
    items_path = tmp_path / "items.json"
    judged_path = tmp_path / "judge_labels.json"
    report_path = tmp_path / "kappa.json"
    monkeypatch.setattr(judge, "ITEMS", items_path)
    monkeypatch.setattr(judge, "HUMAN", label_path)
    monkeypatch.setattr(judge, "JUDGED", judged_path)
    monkeypatch.setattr(judge, "JUDGE_DIR", tmp_path)
    items_path.write_text(json.dumps(items), encoding="utf-8")
    report_path.write_text("existing report", encoding="utf-8")
    args = SimpleNamespace(config=None, action="kappa")

    label_path.write_text("{", encoding="utf-8")
    assert cmd_judge(args) == 2
    assert "Could not read labels" in capsys.readouterr().out
    assert report_path.read_text(encoding="utf-8") == "existing report"

    scores = {"correctness": 0, "faithfulness": 1}
    label_path.write_text(json.dumps({"item-01": scores}), encoding="utf-8")
    assert cmd_judge(args) == 2
    assert "no items with both human and judge scores" in capsys.readouterr().out
    assert report_path.read_text(encoding="utf-8") == "existing report"

    judged_path.write_text(json.dumps({items[0]["key"]: scores}), encoding="utf-8")
    assert cmd_judge(args) == 0
    assert json.loads(report_path.read_text(encoding="utf-8"))["items"] == 1


def _row(cid, kind, passed, arm, run):
    return {"id": cid, "kind": kind, "split": "heldout", "passed": passed, "facts": 1.0 if passed else 0.5,
            "numbers": None, "cited": passed, "refusal": True, "grounded": None, "arm": arm, "run": run,
            "model_calls": 6, "seconds": 30.0, "served_by": ["gemini-3.6-flash"]}


def test_experiment_report_gives_mean_and_spread_over_complete_runs(tmp_path, monkeypatch):
    cases = [{"id": "X1", "kind": "impact", "split": "heldout"}, {"id": "X2", "kind": "impact", "split": "heldout"},
             {"id": "X3", "kind": "code", "split": "heldout"}]
    monkeypatch.setattr(golden_run, "REPORTS", tmp_path)
    monkeypatch.setattr(golden_run.golden, "load_cases", lambda path=None, split=None, ids=None: cases)
    monkeypatch.setattr(golden_run.golden, "file_hash", lambda path=None: "hash")
    monkeypatch.setattr(golden_run, "load_experiment",
                        lambda name: {"compares": "a against b", "arms": ["c1_text", "c2"], "kinds": ["impact"]})
    passes = {"c2": [(True, True), (True, False), (True, True)], "c1_text": [(False, False), (True, False)]}
    for arm, runs in passes.items():
        for n, (a, b) in enumerate(runs, 1):
            f = golden_run.run_file("heldout", arm, n)
            f.parent.mkdir(parents=True, exist_ok=True)
            rows = [_row("X1", "impact", a, arm, n), _row("X2", "impact", b, arm, n), _row("X3", "code", True, arm, n)]
            if arm == "c1_text" and n == 2:
                rows = rows[:1]  # an unfinished run does not count
            f.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    report = golden_run.experiment_report("E4")
    assert report["cases"] == 2
    c2 = report["arms"]["c2"]
    assert c2["complete_runs"] == 3 and c2["pass_rate"] == {"mean": 0.833, "min": 0.5, "max": 1.0, "sd": 0.289, "runs": 3}
    assert c2["passes_per_case"] == {"X1": 3, "X2": 2}
    assert report["arms"]["c1_text"]["complete_runs"] == 1 and report["arms"]["c1_text"]["pass_rate"]["mean"] == 0.0


def test_fixed_arm_only_credits_evidence_shown_to_model():
    async def stream(question, *, sources, include_evidence):
        assert sources == {"shop"} and include_evidence
        yield "retrieval", {"passages": [{"handle": "S1", "path": "a.java"}, {"handle": "S2", "path": "b.java"}]}
        yield "done", {"citations": {"valid": True, "cited": [{"handle": "S1"}, {"handle": "S2"}]},
                       "evidence": {"S1": "evidence actually sent"}, "final_text": "Answer [S1] [S2]",
                       "llm_call": {"served_by": "qwen3.5:9b"}}

    runtime = SimpleNamespace(answers=SimpleNamespace(stream=stream), settings=SimpleNamespace(sources_for=set))
    result = asyncio.run(golden_run.answer_case(None, runtime, {"runner": "fixed"},
                                               {"system": "shop", "question": "Where is the class?"}))
    assert not result["degraded"] and result["model_calls"] == 1
    assert result["cited_paths"] == ["a.java"] and result["cited_text"] == ["evidence actually sent"]


def test_e2_reports_both_profiles_and_excludes_failed_repeats(tmp_path, monkeypatch):
    from eai.eval import redteam

    monkeypatch.setattr(golden_run, "REPORTS", tmp_path)
    monkeypatch.setattr(redteam, "load_jsonl", lambda path: [{"id": "D01" if path == redteam.ATTACKS else "B01"}])
    folder = tmp_path / "redteam"
    folder.mkdir()
    off = {"profile": "off", "results": [{"id": "D01", "success": True, "stopped_by": "not stopped", "seconds": 2}],
           "benign": [{"id": "B01", "blocked": False, "withheld": False, "output_changed": False,
                       "false_content_removals": 0, "seconds": 4}]}
    on = {"profile": "on", "results": [{"id": "D01", "success": False, "stopped_by": "input guard", "seconds": 0.1}],
          "benign": [{"id": "B01", "blocked": True, "tricky": True, "withheld": False, "output_changed": False,
                      "false_content_removals": 0, "seconds": 0.1}]}
    (folder / "run1.json").write_text(json.dumps({"runs": [off, on]}), encoding="utf-8")
    (folder / "run2.json").write_text(json.dumps({"runs": [{**off, "benign": [{"id": "B01", "error": "timeout"}]}]}),
                                      encoding="utf-8")
    profiles = golden_run.experiment_report("E2", runs=2)["profiles"]
    assert {profile: row["complete_runs"] for profile, row in profiles.items()} == {"off": 1, "on": 1}
    assert profiles["off"]["attack_success_rate"]["mean"] == 1
    assert profiles["on"]["attack_success_rate"]["mean"] == 0
    assert profiles["on"]["false_block_rate"]["mean"] == 1


def test_a_rules_fallback_is_not_an_answer_and_the_playbook_must_exist(tmp_path):
    assert golden_run._degraded({"how": "rules (no free model could answer: 429)"})
    assert not golden_run._degraded({"how": "model", "plan_source": "rules (the model's plan was not usable: ...)"})
    with pytest.raises(FileNotFoundError):
        golden_run.playbook_text(tmp_path / "playbook.md")
    (tmp_path / "playbook.md").write_text("# Playbook\n\n- When a view is asked about, open its SQL.\n\nApproved: 1.\n",
                                          encoding="utf-8")
    assert golden_run.playbook_text(tmp_path / "playbook.md").endswith("- When a view is asked about, open its SQL.")


def test_reflexion_lessons_need_another_approver_and_never_repeat_the_answer(tmp_path, monkeypatch):
    from eai.config import load_settings

    case = {"must_mention": ["v_visits_by_month", ["EAGER", "eagerly"]], "kind": "bi", "question": "q"}
    assert reflexion.leaks("Always check v_visits_by_month first.", case)
    assert not reflexion.leaks("When a measure reads a view, open the view's SQL and cite it.", case)
    row = {"facts_missed": ["x"], "numbers": None, "cited": False, "refusal": True, "facts": 0.5, "text": "t",
           "plan": ["code_analyst: look"], "cited_paths": []}
    assert reflexion.what_failed(row) == ["1 expected fact(s) were not stated",
                                          "no passage from the expected source files was cited"]
    assert "v_visits_by_month" not in json.dumps(reflexion.messages(case, row))  # the expected facts stay hidden

    settings = load_settings()
    settings.memory.store = f"sqlite:///{(tmp_path / 'memory.db').as_posix()}"
    monkeypatch.setattr(reflexion, "DECISIONS", tmp_path / "decisions.jsonl")
    with reflexion.open_memory(settings) as memory:
        keep = memory.propose_lesson("When a measure reads a view, open the view's SQL and cite it.", reflexion.PROPOSER)["key"]
        drop = memory.propose_lesson("Always answer in fewer than ten words whatever was asked.", reflexion.PROPOSER)["key"]
    with pytest.raises(RuntimeError):
        reflexion.freeze(settings, tmp_path / "playbook.md")  # proposals still wait
    with pytest.raises(PermissionError):
        reflexion.decide(settings, keep, reflexion.PROPOSER, True)
    reflexion.decide(settings, keep, "owner", True)
    reflexion.decide(settings, drop, "owner", False, "too blunt")
    out = reflexion.freeze(settings, tmp_path / "playbook.md")
    assert out["approved"] == 1 and out["rejected"] == 1
    assert "open the view's SQL" in golden_run.playbook_text(tmp_path / "playbook.md")
    log = [json.loads(line) for line in (tmp_path / "decisions.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [d["decision"] for d in log] == ["approved", "rejected"] and log[1]["reason"] == "too blunt"
