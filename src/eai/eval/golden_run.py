"""Phase 5: run the golden set through an arm (one way of answering) and score it with the frozen checker.

Golden-set arms (eval/experiments/arms.yaml):
  c0           the fixed retrieval and answer pipeline
  assistant    the web app's Ask path (retrieved sources, the explanatory prompt, the checks)
  chat         the web app's whole Chat: the checked project tools first, then the Ask path
  c1           the single agent with every read tool
  c1_text      the single agent with the text tools only (search, get_passage): no graph, no database
  c2           the team, hybrid retrieval with the reranker, no playbook
  c2_no_graph  the same team with graph lookups disabled
  c2_bm25      the team, retrieval by BM25 alone
  c2_playbook  the team with the approved Reflexion playbook as background

An experiment (eval/experiments/E*.yaml) compares arms on a subset of the cases. Each arm's answers
are kept once per run number in eval/reports/golden/<split>/<arm>/run<n>.jsonl and shared between the
experiments, so the team's plain run serves E1, E3 and E4. E2 uses the separate red-team fixtures.

A run is resumable: a case already answered is skipped. An answer made while no free model could reply
(the rules fallback) is not an answer of the arm: it is not saved, and the run stops after two in a row,
to be continued when the free quota is back.
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

import yaml

from eai.answer.citations import handles_in
from eai.config import PROJECT_ROOT
from eai.eval import golden

EXPERIMENTS = PROJECT_ROOT / "eval" / "experiments"
REPORTS = Path(os.environ.get("EAI_GOLDEN_REPORTS") or PROJECT_ROOT / "eval" / "reports" / "golden")
# Another frozen case file (for example eval/golden/heldout-v2.jsonl, the accuracy work's held-out set).
CASES = Path(os.environ.get("EAI_GOLDEN_CASES") or golden.CASES)
PLAYBOOK = PROJECT_ROOT / "eval" / "golden" / "playbook.md"
NO_MODEL_MARKS = ("no free model could answer", "no model configured")


def load_arms(path: Path | None = None) -> dict[str, dict]:
    return yaml.safe_load((path or EXPERIMENTS / "arms.yaml").read_text(encoding="utf-8"))["arms"]


def load_experiment(name: str) -> dict:
    return yaml.safe_load((EXPERIMENTS / f"{name}.yaml").read_text(encoding="utf-8"))


def playbook_text(path: Path = PLAYBOOK) -> str:
    """The frozen playbook's lessons (its "- " lines), in the form memory gives approved lessons to a run."""
    if not path.exists():
        raise FileNotFoundError(f"{path} does not exist: approve the lessons and freeze the playbook first "
                                "(eai reflexion --freeze).")
    lessons = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("- ")]
    if not lessons:
        raise ValueError(f"{path} holds no lessons.")
    return "Lessons the team approved:\n" + "\n".join(lessons)


def run_file(split: str, arm: str, run: int) -> Path:
    return REPORTS / split / arm / f"run{run}.jsonl"


def read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _commit() -> str:
    """The code version a run was made with: the commit, marked when the working tree differs from it."""
    try:
        def git(*a):
            return subprocess.run(["git", *a], cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=20).stdout.strip()
        return git("rev-parse", "--short", "HEAD") + ("+changes" if git("status", "--porcelain") else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _degraded(obj) -> bool:
    text = json.dumps(obj, default=str).lower()
    return any(mark in text for mark in NO_MODEL_MARKS)


def _blocked_answer(message: str, started_at: float) -> dict:
    return {"text": message, "cited_paths": [], "cited_text": [], "blocked": True, "degraded": False,
            "model_calls": 0, "tool_calls": 0, "served_by": [], "seconds": round(time.perf_counter() - started_at, 1)}


async def _routed(runtime, question: str, systems: list[str]):
    """The web app's Chat routes (checked project tools) for this question, or None. A question the guard stops
    is left to the normal path, which reports the block the same way for every arm."""
    from eai.answer.routes import routed_answer

    guard = getattr(runtime, "guard", None)
    if guard is not None and not guard.check_input(question).allowed:
        return None
    return await routed_answer(runtime, question, {"systems": systems, "how": "chosen", "reason": "the case's system"})


async def answer_case(svc, runtime, arm: dict, case: dict, background: str = "") -> dict:
    """One case through one arm, as the uniform record the checker reads, plus what the run cost."""
    systems = [case["system"]]
    t0 = time.perf_counter()
    routed = await _routed(runtime, case["question"], systems) if arm.get("routes") else None
    if routed is not None:
        # chat: a checked project tool answered first, as in the web app's Chat (eai.answer.routes).
        from eai.agents.graph import cost_summary

        text, info, _ = routed
        shown = {p["handle"]: p for p in (info["passages"] if "passages" in info else [info["passage"]])}
        evidence = [{"path": shown[h]["path"], "start_line": shown[h].get("start_line"),
                     "end_line": shown[h].get("end_line"), "text": shown[h].get("excerpt") or ""}
                    for c in info["citations"]["cited"] if (h := c["handle"]) in shown]
        llm = cost_summary(info.get("calls") or [])
        degraded = False  # an answer of the arm even when no model was needed (the impact check, a review)
        extra = {"verified": bool(info["citations"].get("valid")) and bool(evidence), "tool_calls": 0,
                 "route": "data_answer" if info.get("data") is not None and "passage" in info else info.get("prompt"),
                 "support": (info["citations"].get("support") or {}).get("status"), "rewritten": False,
                 "abstained": False}
    elif arm["runner"] in ("fixed", "assistant"):
        from eai.agents.graph import cost_summary

        # fixed: the C0 baseline. assistant: the production Ask path the web app uses (evidence discovery, the
        # explanatory prompt, the source review, the code checks and the one rewrite). With "routes" (the chat
        # arm) the checked project tools above came first and none of them took the question.
        production = {"verify_support": True, "enhance_evidence": True, "answer_mode": "auto"}
        passages, done, first = {}, {}, None
        async for name, payload in runtime.answers.stream(
                case["question"], sources=runtime.settings.sources_for(systems), include_evidence=True,
                **(production if arm["runner"] == "assistant" else {})):
            if name == "retrieval":
                passages = {p["handle"]: p for p in payload["passages"]}
            elif name == "answer":
                first = payload.get("final_text")
            elif name == "done":
                done = payload
        citations = done["citations"]
        if done.get("blocked"):
            return _blocked_answer(done["final_text"], t0)
        shown = done.get("evidence", {})
        evidence = [{"path": passages[h]["path"], "start_line": passages[h].get("start_line"),
                     "end_line": passages[h].get("end_line"), "text": shown[h]} for c in citations["cited"]
                    if (h := c["handle"]) in shown]
        call = done.get("llm_call")
        llm = cost_summary([call] if call else [])
        text = done["final_text"]
        degraded = not llm["model_calls"] and not citations.get("abstained")
        extra = {"verified": citations["valid"] and bool(evidence), "tool_calls": 0,
                 "own_checks": citations.get("checks"),
                 "support": (citations.get("support") or {}).get("status"),
                 "rewritten": first is not None and first != text, "abstained": bool(citations.get("abstained"))}
    elif arm["runner"] == "single":
        from eai.agents.baseline import run_single_agent

        guard = svc.ctx.guard
        if guard is not None:
            verdict = guard.check_input(case["question"])
            if not verdict.allowed:
                return _blocked_answer(verdict.message, t0)
        r = await run_single_agent(svc.ctx, case["question"], systems, arm.get("role", "single_agent"))
        evidence, llm, text = r["evidence"], r["llm"], r["text"]
        if guard is not None:
            text = guard.check_output(text, [e.get("text") or "" for e in evidence]).text
            cited = set(handles_in(text))
            evidence = [e for e in evidence if e["handle"] in cited]
        extra = {"verified": r["verified"], "tool_calls": r["tool_calls"], "how": r["how"], "tools": r["tools"]}
        degraded = _degraded(r["how"])
    else:
        events = [e async for e in svc.stream(case["question"], systems, background=background)]
        event = events[-1]
        if event.get("blocked"):
            return _blocked_answer(event["message"], t0)
        state = await svc.values(event["thread_id"])
        a = state["answer"]
        evidence, llm, text = a["evidence"], a["llm"], a["text"]
        extra = {"verified": a["verified"], "tool_calls": a["tool_calls"], "replans": a["replans"],
                 "own_checks": (a.get("citations") or {}).get("checks"),
                 "plan_source": a["plan_source"], "plan": [f"{s['agent']}: {s['goal']}" for s in a["plan"]],
                 "problems": a["problems"], "thread_id": state.get("thread_id"),
                 "partial": a.get("partial", False), "removed_statements": a.get("removed_statements", 0),
                 "draft": a.get("draft"), "seed": state.get("seed"),
                 "tools": [e["tool"] for e in events if e["event"] == "tool_result"]}
        degraded = _degraded([a["plan_source"], a["checked_by"], state.get("trace"), a["problems"]])
    from eai.answer import checks as code_checks
    from eai.config import ChecksConfig

    cited_text = [e.get("text") or "" for e in evidence]
    # Made-up claims, measured the same way for every arm (and with the checks on or off in the app): the final
    # text against the graph and the cited excerpts. Quotes are already removed from a final text and the
    # fact-check model is left out here (seconds per answer); the run's own record keeps both.
    shown = {f"E{i}": f"{e.get('path') or ''} lines {e.get('start_line') or ''}-{e.get('end_line') or ''}\n{t}"
             for i, (e, t) in enumerate(zip(evidence, cited_text, strict=True))}
    settings = getattr(runtime, "settings", None)
    answers = getattr(runtime, "answers", None)
    measured = code_checks.run(ChecksConfig(quotes=False, factcheck=False), text, case["question"], shown,
                               getattr(runtime, "graph", None), settings.sources_for(systems) if settings else None,
                               list(settings.systems()) if hasattr(settings, "systems") else [],
                               answers.lineage() if hasattr(answers, "lineage") else None)
    own = (extra.pop("own_checks", None) or {}) if isinstance(extra, dict) else {}
    extra["made_up"] = {"names": measured["unknown_names"], "numbers": measured["untraced_numbers"],
                        "links": measured["unconfirmed_links"], "count": code_checks.made_up_claims(measured),
                        "quotes_given": own.get("quotes", {}).get("given"),
                        "quotes_failed": len(own.get("quotes", {}).get("failed", [])) if own else None,
                        "contradicted": len(own.get("contradicted", [])) if own else None,
                        "checks_ran": own.get("ran")}
    return {"text": text, "cited_paths": [e.get("path") or "" for e in evidence],
            "cited_text": cited_text, "unknown_names": measured["unknown_names"],
            "degraded": degraded or not llm["model_calls"],
            "model_calls": llm["model_calls"], "served_by": llm["served_by"],
            "reported_cost_total": llm["reported_cost_total"],
            "calls_without_cost_information": llm["calls_without_cost_information"],
            "seconds": round(time.perf_counter() - t0, 1), **extra}


def run_arm(settings, arm_name: str, split: str, run: int = 1, ids: list[str] | None = None,
            kinds: list[str] | None = None, limit: int | None = None) -> dict:
    """Answer the split's cases with the arm and append each scored answer to the run file."""
    import asyncio

    from eai.agents import AgentService
    from eai.observability import operation
    from eai.runtime import build_runtime

    arm = load_arms()[arm_name]
    if settings.llm.provider == "ollama" and arm_name in {"c0", "c1", "c2", "c2_no_graph"}:
        # The single agent spends this budget in one step. The team shares it across its steps.
        settings.agents.max_tool_calls_per_run = min(settings.agents.max_tool_calls_per_run,
                                                     settings.agents.max_tool_calls)
    cases = [c for c in golden.load_cases(CASES, split=split, ids=ids) if not kinds or c["kind"] in kinds]
    out = run_file(split, arm_name, run)
    prior = read_rows(out)
    if settings.llm.provider == "ollama":
        mixed = {m for r in prior for m in r.get("served_by", [])} - {settings.llm.model}
        if mixed:
            raise ValueError(f"Run already contains results from {sorted(mixed)}. Set EAI_GOLDEN_REPORTS to a new directory.")
    done = {r["id"] for r in prior}
    todo = [c for c in cases if c["id"] not in done][: limit or None]
    background = playbook_text() if arm.get("playbook") else ""
    if arm.get("retrieval_mode"):
        settings.retrieval.default_mode = arm["retrieval_mode"]
    rt = build_runtime(settings) if todo else None
    if rt is not None and arm.get("retrieval_mode"):
        # The search tool lets a model pick a mode. This arm has one mode only.
        plain = rt.retriever.search
        rt.retriever.search = lambda q, top_k=None, mode=None, *a, **kw: plain(q, top_k, arm["retrieval_mode"], *a, **kw)
    stopped = None
    out.parent.mkdir(parents=True, exist_ok=True)
    commit = _commit()

    async def go():
        nonlocal stopped
        misses = 0
        from eai.eval.heat import HeatGuard

        heat = HeatGuard.from_env()  # EAI_HEAT_GUARD=1: GPU freeze/resume and batch pauses between cases
        async with AgentService.open(settings, rt, checkpoints="memory",
                                     use_knowledge_graph=arm.get("knowledge_graph", True)) as svc:
            for c in todo:
                if heat is not None:
                    heat.before_case()
                try:
                    with operation("evaluation", case=c["id"], arm=arm_name, split=split) as record:
                        ans = await answer_case(svc, rt, arm, c, background)
                        if ans.get("degraded"):
                            record.fail("no_model_answer")
                    if settings.llm.provider == "ollama" and set(ans["served_by"]) - {settings.llm.model}:
                        raise ValueError(f"Unexpected model served the case: {ans['served_by']}")
                except Exception as exc:  # the run file keeps only real answers
                    ans = {"degraded": True, "error": f"{type(exc).__name__}: {exc}"[:300]}
                if ans.get("degraded"):
                    misses += 1
                    error = ans.get("error") or "rules fallback"
                    err_path = out.with_suffix(".errors.jsonl")
                    with err_path.open("a", encoding="utf-8", newline="\n") as f:
                        f.write(json.dumps({"id": c["id"], "error": error,
                                            "at": datetime.now(UTC).isoformat(timespec="seconds")}) + "\n")
                    print(f"{c['id']}: no model answer ({error}); can be retried", flush=True)
                    if misses >= 2:
                        stopped = "no free model answered twice in a row; continue later with the same command"
                        return
                    continue
                misses = 0
                row = {**golden.check(c, ans), "arm": arm_name, "run": run, "system": c["system"],
                       "at": datetime.now(UTC).isoformat(timespec="seconds"), "commit": commit,
                       **{k: v for k, v in ans.items() if k != "degraded"}}
                with out.open("a", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
                print(f"{c['id']} {arm_name} run{run}: {'pass' if row['passed'] else 'FAIL'} facts={row['facts']} "
                      f"cited={row['cited']} calls={row['model_calls']} {row['seconds']}s", flush=True)

    if rt is not None:
        try:
            asyncio.run(go())
        finally:
            rt.close()
    rows = [r for r in read_rows(out) if r["id"] in {c["id"] for c in cases}]
    return {"arm": arm_name, "split": split, "run": run, "cases_sha256": golden.file_hash(CASES), "file": str(out),
            "answered": len(rows), "of": len(cases), "stopped": stopped, "summary": golden.summarise(rows) if rows else None}


# --------------------------------------------------------------------------------------------- experiments

def _mean_spread(values: list[float]) -> dict:
    return {"mean": round(statistics.mean(values), 3), "min": round(min(values), 3), "max": round(max(values), 3),
            "sd": round(statistics.stdev(values), 3) if len(values) > 1 else None, "runs": len(values)}


def arm_runs(split: str, arm: str, case_ids: set[str], runs: int) -> list[list[dict]]:
    """The arm's complete runs over these cases (a run missing a case is left out and reported)."""
    out = []
    for n in range(1, runs + 1):
        rows = [r for r in read_rows(run_file(split, arm, n)) if r["id"] in case_ids]
        if rows and len(rows) == len(case_ids) and {r["id"] for r in rows} == case_ids:
            out.append(rows)
    return out


def experiment_report(name: str, split: str = "heldout", runs: int = 3) -> dict:
    """Mean and spread per arm over the complete runs, and the per-case pass counts for the comparison."""
    exp = load_experiment(name)
    if "profiles" in exp:
        from eai.eval.redteam import experiment_report as redteam_report

        return redteam_report(exp, runs)
    cases = [c for c in golden.load_cases(CASES, split=split) if not exp.get("kinds") or c["kind"] in exp["kinds"]]
    ids = {c["id"] for c in cases}
    report = {"experiment": name, "compares": exp["compares"], "split": split, "cases": len(cases),
              "kinds": exp.get("kinds") or "all", "cases_sha256": golden.file_hash(CASES), "arms": {}}
    for arm in exp["arms"]:
        complete = arm_runs(split, arm, ids, runs)
        failures = [r for n in range(1, runs + 1)
                    for r in read_rows(run_file(split, arm, n).with_suffix(".errors.jsonl")) if r["id"] in ids]
        entry = {"complete_runs": len(complete), "wanted_runs": runs, "failed_attempts": len(failures)}
        if complete:
            entry["pass_rate"] = _mean_spread([sum(r["passed"] for r in rows) / len(rows) for rows in complete])
            for key in ("facts", "grounded"):
                vals = [golden.summarise(rows)[key] for rows in complete]
                if all(v is not None for v in vals):
                    entry[key] = _mean_spread(vals)
            entry["cited"] = _mean_spread([sum(r["cited"] is True for r in rows)
                                           / max(1, sum(r["cited"] is not None for r in rows)) for rows in complete])
            entry["refusal_right"] = _mean_spread([sum(bool(r["refusal"]) for r in rows) / len(rows) for rows in complete])
            entry["model_calls_per_case"] = _mean_spread([sum(r["model_calls"] for r in rows) / len(rows)
                                                          for rows in complete])
            entry["tool_calls_per_case"] = _mean_spread([sum(r.get("tool_calls", 0) for r in rows) / len(rows)
                                                         for rows in complete])
            entry["seconds_per_case"] = _mean_spread([sum(r["seconds"] for r in rows) / len(rows) for rows in complete])
            entry["median_seconds"] = _mean_spread([statistics.median(r["seconds"] for r in rows) for rows in complete])
            entry["p95_seconds"] = _mean_spread([
                sorted(r["seconds"] for r in rows)[(95 * len(rows) - 1) // 100] for rows in complete])
            entry["served_by"] = sorted({m for rows in complete for r in rows for m in r.get("served_by") or []})
            entry["passes_per_case"] = {cid: sum(r["passed"] for rows in complete for r in rows if r["id"] == cid)
                                        for cid in sorted(ids)}
            by_kind = {}
            for kind in golden.KINDS:
                kind_ids = {c["id"] for c in cases if c["kind"] == kind}
                if kind_ids:
                    by_kind[kind] = _mean_spread([sum(r["passed"] for r in rows if r["id"] in kind_ids) / len(kind_ids)
                                                  for rows in complete])
            entry["pass_rate_by_kind"] = by_kind
        report["arms"][arm] = entry
    return report


# ------------------------------------------------------------------------------------------ experiment log

LOG = PROJECT_ROOT / "docs" / "experiment-log.md"
NOTES = EXPERIMENTS / "notes.md"


def run_entries() -> list[dict]:
    """One entry per run file: what was run, when, on which code and models, and what the checker found."""
    entries = []
    for path in sorted(REPORTS.glob("*/*/run[0-9]*.jsonl")):
        if not path.stem[3:].isdigit():
            continue
        rows = read_rows(path)
        if not rows:
            continue
        split, arm = path.parent.parent.name, path.parent.name
        total = len([c for c in golden.load_cases(CASES, split=split)])
        summary = golden.summarise(rows)
        stamps = sorted(r["at"] for r in rows if r.get("at"))
        entries.append({
            "split": split, "arm": arm, "run": rows[0]["run"],
            "when": (f"{stamps[0][:16]} to {stamps[-1][:16]}" if stamps
                     else datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(timespec="minutes")[:16]),
            "commit": ", ".join(sorted({r.get("commit") or "not recorded" for r in rows})),
            "answered": f"{len(rows)}/{total}", "passed": summary["passed"], "facts": summary["facts"],
            "cited": summary["cited"], "refusal": summary["refusal"], "grounded": summary["grounded"],
            "model_calls": sum(r["model_calls"] for r in rows),
            "served_by": ", ".join(sorted({m for r in rows for m in r.get("served_by") or []})),
            "minutes": round(sum(r["seconds"] for r in rows) / 60, 1)})
    return sorted(entries, key=lambda e: (e["when"], e["arm"], e["run"]))


def write_log(path: Path = LOG) -> Path:
    """docs/experiment-log.md, rebuilt from the run files; eval/experiments/notes.md is appended as written."""
    lines = ["# Experiment log (Phase 5)", "",
             "Generated by `eai golden log` from the run files in `eval/reports/golden/` (one line per run of an",
             "arm). The arms are defined in `eval/experiments/arms.yaml`, the experiments in",
             f"`eval/experiments/E1.yaml` to `E4.yaml`. Golden set SHA-256: `{golden.file_hash(CASES)[:16]}...`.",
             "Every model call went to a free model; the column \"served by\" names the models that answered.", "",
             "| When (UTC) | Split | Arm | Run | Code | Answered | Passed | Facts | Cited | Refusal right | Grounded "
             "| Model calls | Served by | Minutes |", "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for e in run_entries():
        lines.append(f"| {e['when']} | {e['split']} | {e['arm']} | {e['run']} | {e['commit']} | {e['answered']} | "
                     f"{e['passed']} | {e['facts']} | {e['cited']} | {e['refusal']} | {e['grounded']} | "
                     f"{e['model_calls']} | {e['served_by']} | {e['minutes']} |")
    lines += ["", "Passed: every expected fact and number stated, an expected file cited, and a refusal exactly when",
              "expected (the frozen checker, `src/eai/eval/golden.py`). Facts: mean share of expected facts stated.",
              "Grounded: mean share of an answer's numbers found in its cited evidence."]
    if NOTES.exists():
        lines += ["", NOTES.read_text(encoding="utf-8").strip()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return path
