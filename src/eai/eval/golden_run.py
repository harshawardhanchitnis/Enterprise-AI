"""Phase 5: run the golden set through an arm (one way of answering) and score it with the frozen checker.

Arms (eval/experiments/arms.yaml):
  c1           the single agent with every read tool
  c1_text      the single agent with the text tools only (search, get_passage): no graph, no database
  c2           the team, hybrid retrieval with the reranker, no playbook
  c2_bm25      the team, retrieval by BM25 alone
  c2_playbook  the team with the approved Reflexion playbook as background

An experiment (eval/experiments/E*.yaml) compares two arms on a subset of the cases. Each arm's answers
are kept once per run number in eval/reports/golden/<split>/<arm>/run<n>.jsonl and shared between the
experiments, so the team's plain run serves E1, E2, E3 and E4.

A run is resumable: a case already answered is skipped. An answer made while no free model could reply
(the rules fallback) is not an answer of the arm: it is not saved, and the run stops after two in a row,
to be continued when the free quota is back.
"""

from __future__ import annotations

import json
import statistics
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

import yaml

from eai.config import PROJECT_ROOT
from eai.eval import golden

EXPERIMENTS = PROJECT_ROOT / "eval" / "experiments"
REPORTS = PROJECT_ROOT / "eval" / "reports" / "golden"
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


async def answer_case(svc, arm: dict, case: dict, background: str = "") -> dict:
    """One case through one arm, as the uniform record the checker reads, plus what the run cost."""
    systems = [case["system"]]
    t0 = time.perf_counter()
    if arm["runner"] == "single":
        from eai.agents.baseline import run_single_agent

        r = await run_single_agent(svc.ctx, case["question"], systems, arm.get("role", "single_agent"))
        evidence, llm, text = r["evidence"], r["llm"], r["text"]
        extra = {"verified": r["verified"], "tool_calls": r["tool_calls"], "how": r["how"], "tools": r["tools"]}
        degraded = _degraded(r["how"])
    else:
        events = [e async for e in svc.stream(case["question"], systems, background=background)]
        state = await svc.values(events[-1]["thread_id"])
        a = state["answer"]
        evidence, llm, text = a["evidence"], a["llm"], a["text"]
        extra = {"verified": a["verified"], "tool_calls": a["tool_calls"], "replans": a["replans"],
                 "plan_source": a["plan_source"], "plan": [f"{s['agent']}: {s['goal']}" for s in a["plan"]],
                 "problems": a["problems"], "thread_id": state.get("thread_id")}
        degraded = _degraded([a["plan_source"], a["checked_by"], state.get("trace"), a["problems"]])
    return {"text": text, "cited_paths": [e.get("path") or "" for e in evidence],
            "cited_text": [e.get("text") or "" for e in evidence], "degraded": degraded or not llm["model_calls"],
            "model_calls": llm["model_calls"], "served_by": llm["served_by"],
            "reported_cost_total": llm["reported_cost_total"],
            "calls_without_cost_information": llm["calls_without_cost_information"],
            "seconds": round(time.perf_counter() - t0, 1), **extra}


def run_arm(settings, arm_name: str, split: str, run: int = 1, ids: list[str] | None = None,
            kinds: list[str] | None = None, limit: int | None = None) -> dict:
    """Answer the split's cases with the arm and append each scored answer to the run file."""
    import asyncio

    from eai.agents import AgentService
    from eai.runtime import build_runtime

    arm = load_arms()[arm_name]
    cases = [c for c in golden.load_cases(split=split, ids=ids) if not kinds or c["kind"] in kinds]
    out = run_file(split, arm_name, run)
    done = {r["id"] for r in read_rows(out)}
    todo = [c for c in cases if c["id"] not in done][: limit or None]
    background = playbook_text() if arm.get("playbook") else ""
    if arm.get("retrieval_mode"):
        settings.retrieval.default_mode = arm["retrieval_mode"]
    rt = build_runtime(settings)
    if arm.get("retrieval_mode"):  # the search tool lets a model pick a mode: this arm has one mode only
        plain = rt.retriever.search
        rt.retriever.search = lambda q, top_k=None, mode=None, *a, **kw: plain(q, top_k, arm["retrieval_mode"], *a, **kw)
    stopped = None
    out.parent.mkdir(parents=True, exist_ok=True)
    commit = _commit()

    async def go():
        nonlocal stopped
        misses = 0
        async with AgentService.open(settings, rt) as svc:
            for c in todo:
                try:
                    ans = await answer_case(svc, arm, c, background)
                except Exception as exc:  # the run file keeps only real answers
                    ans = {"degraded": True, "error": f"{type(exc).__name__}: {exc}"[:300]}
                if ans.get("degraded"):
                    misses += 1
                    print(f"{c['id']}: no model answer ({ans.get('error') or 'rules fallback'}); not saved", flush=True)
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

    try:
        asyncio.run(go())
    finally:
        rt.close()
    rows = [r for r in read_rows(out) if r["id"] in {c["id"] for c in cases}]
    return {"arm": arm_name, "split": split, "run": run, "cases_sha256": golden.file_hash(), "file": str(out),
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
        if {r["id"] for r in rows} == case_ids:
            out.append(rows)
    return out


def experiment_report(name: str, split: str = "heldout", runs: int = 3) -> dict:
    """Mean and spread per arm over the complete runs, and the per-case pass counts for the comparison."""
    exp = load_experiment(name)
    cases = [c for c in golden.load_cases(split=split) if not exp.get("kinds") or c["kind"] in exp["kinds"]]
    ids = {c["id"] for c in cases}
    report = {"experiment": name, "compares": exp["compares"], "split": split, "cases": len(cases),
              "kinds": exp.get("kinds") or "all", "cases_sha256": golden.file_hash(), "arms": {}}
    for arm in exp["arms"]:
        complete = arm_runs(split, arm, ids, runs)
        entry = {"complete_runs": len(complete), "wanted_runs": runs}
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
            entry["seconds_per_case"] = _mean_spread([sum(r["seconds"] for r in rows) / len(rows) for rows in complete])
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
    for path in sorted(REPORTS.glob("*/*/run*.jsonl")):
        rows = read_rows(path)
        if not rows:
            continue
        split, arm = path.parent.parent.name, path.parent.name
        total = len([c for c in golden.load_cases(split=split)])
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
             f"`eval/experiments/E1.yaml` to `E4.yaml`. Golden set SHA-256: `{golden.file_hash()[:16]}...`.",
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
