"""Run separately recorded new-source experiments with a pinned local model and corpus snapshot.

Development and held-out sets are separate. Existing golden E1/E2/E4 artifacts are never written.
Each new output directory is claimed exclusively; snapshots are checked before and after each run.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

import httpx

from eai.config import PROJECT_ROOT, load_settings
from eai.eval.sources_eval import FILES, run_answers


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def code_snapshot() -> dict:
    patterns = ("src/**/*.py", "prompts/**/*.yaml", "config/settings.yaml", "eval/experiments/*.yaml",
                "eval/sources/*.jsonl", "scripts/run_sources_evaluation.py", "demo-estate/**/*.operations.json",
                "demo-estate/**/*.md")
    return {p.relative_to(PROJECT_ROOT).as_posix(): digest(p)
            for pattern in patterns for p in sorted(PROJECT_ROOT.glob(pattern)) if p.is_file()}


def historic_artifacts() -> dict:
    paths = [PROJECT_ROOT / "eval/golden/cases.jsonl"]
    prior = PROJECT_ROOT / "eval/reports/qwen35"
    paths.extend(p for p in prior.rglob("*") if p.is_file() and p.suffix in {".json", ".jsonl"})
    return {p.relative_to(PROJECT_ROOT).as_posix(): digest(p) for p in sorted(paths) if p.is_file()}


def write(path, data):
    path.write_text(json.dumps(data, indent=2, default=str, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="New directory, never overwrite an earlier run")
    parser.add_argument("--split", choices=["dev", "heldout"], default="dev")
    parser.add_argument("--final", action="store_true", help="Run held-out cases after freezing changes")
    parser.add_argument("--repeats", type=int, choices=range(1, 4), default=1)
    parser.add_argument("--only", help="Development case IDs for diagnosis; never used to select held-out cases")
    parser.add_argument("--case-file", type=Path, help="A separately authored JSONL set; original sets are unchanged")
    args = parser.parse_args()
    if args.split == "heldout" and (not args.final or args.only):
        parser.error("Held-out runs require --final and the complete split; do not tune after looking at results.")
    if args.case_file:
        case_file = args.case_file.resolve()
        case_file.relative_to(PROJECT_ROOT / "eval/sources")
        if not case_file.is_file() or case_file.suffix != ".jsonl":
            parser.error("The case file must be an existing JSONL file in eval/sources.")
        FILES.clear()
        FILES[case_file.stem] = case_file
    args.out.mkdir(parents=True, exist_ok=False)
    out = args.out.resolve()
    # Local free model only. Do not read hosted credentials from the developer's dotenv.
    os.environ["EAI_DOTENV"] = str(out / "no-dotenv")
    os.environ["EAI_LLM_PROVIDER"] = "ollama"
    os.environ["EAI_LLM_MODEL"] = "qwen3.5:9b"
    os.environ["EAI_LLM_CONTEXT_WINDOW"] = "8192"
    os.environ["OLLAMA_BASE_URL"] = "http://127.0.0.1:11434/v1"
    os.environ["HF_HUB_OFFLINE"] = "1"
    cfg = load_settings()
    state = out / "state"
    state.mkdir()
    cfg = replace(cfg, llm=replace(cfg.llm, provider="ollama", model="qwen3.5:9b", context_window=8192),
                  agents=replace(cfg.agents, checkpoints="memory", control_db=state / "control.db",
                                 approval_key=state / "approval.key", change_desk=state / "desk.db"))
    tags = httpx.get("http://127.0.0.1:11434/api/tags", timeout=10).json()["models"]
    model = next(m for m in tags if m["name"] == cfg.llm.model)
    files, historic = code_snapshot(), historic_artifacts()
    snapshot = {"created_at": datetime.now(UTC).isoformat(), "git_head": subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=PROJECT_ROOT, capture_output=True, text=True, check=True).stdout.strip(),
        "code_and_case_sha256": files, "historical_artifacts_sha256": historic,
        "index_manifest": json.loads((cfg.index_dir / "manifest.json").read_text()),
        "graph_sha256": digest(PROJECT_ROOT / "data/graph.db"),
        "passages_sha256": digest(cfg.index_dir / "passages.jsonl"),
        "sandbox_sha256": {s: digest(b.database) for s, b in cfg.sandboxes(built_only=True).items()},
        "model": {k: model[k] for k in ("name", "digest", "size")},
        "llm": asdict(cfg.llm), "retrieval": asdict(cfg.retrieval), "guard": asdict(cfg.guard),
        "tool_budget_per_specialist": cfg.agents.max_tool_calls,
        "tool_budget_per_run": cfg.agents.max_tool_calls_per_run, "split": args.split,
        "scope": ("New-source C2 evaluation; separate from historical E1/E2/E4. "
                  + ("Frozen held-out assessment; no tuning on these results." if args.split == "heldout"
                     else "Development-only diagnosis and tuning."))}
    write(out / "snapshot.json", snapshot)
    reports = []
    for repeat in range(1, args.repeats + 1):
        for which in FILES:
            if code_snapshot() != files or historic_artifacts() != historic:
                raise RuntimeError("Code/cases or historical results changed after this snapshot; start a new run.")
            report = run_answers(cfg, which, "c2", args.split, args.only.split(",") if args.only else None)
            report.update(repeat=repeat, finished_at=datetime.now(UTC).isoformat(), snapshot="snapshot.json")
            unexpected = {m for row in report["rows"] for m in row.get("served_by", [])} - {cfg.llm.model}
            if unexpected:
                raise RuntimeError(f"Unexpected model served answers: {unexpected}")
            write(out / f"{which}-run{repeat}.json", report)
            reports.append({"which": which, "repeat": repeat, "cases": report["cases"],
                            "answered": report["answered"], "summary": report["summary"]})
            write(out / "summary.json", {"status": "in_progress", "runs": reports})
    unchanged = historic_artifacts() == historic and code_snapshot() == files
    complete = all(r["answered"] == r["cases"] for r in reports)
    write(out / "summary.json", {"status": "complete" if complete and unchanged else "incomplete",
                                 "frozen_inputs_unchanged": unchanged, "historical_results_unchanged": historic_artifacts() == historic,
                                 "runs": reports})
    print(f"New-source {args.split} run finished. Evidence: {out}", flush=True)
    return int(not (complete and unchanged))


if __name__ == "__main__":
    raise SystemExit(main())
