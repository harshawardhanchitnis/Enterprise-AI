"""Run the pinned dbt and wiki question sets with a single local model."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path

import httpx

from eai.config import PROJECT_ROOT, load_settings
from eai.eval.sources_eval import FILES, run_answers

HERE = Path(__file__).resolve().parent
MODEL = "qwen3.5:9b"


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def freeze() -> dict[str, str]:
    paths = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=PROJECT_ROOT, text=True,
    ).split("\0")
    result = {p: digest(PROJECT_ROOT / p) for p in sorted(set(paths)) if p and (PROJECT_ROOT / p).is_file()}
    for name in ("data/graph.db", "data/index/passages.jsonl", "data/index/manifest.json",
                 "data/repos/fetched.json"):
        result[name] = digest(PROJECT_ROOT / name)
    return result


def write(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", choices=["dev", "heldout"])
    parser.add_argument("--port", type=int, default=11434)
    parser.add_argument("--context", type=int, choices=[4096, 8192, 16384], default=16384,
                        help="Match the Ollama server's configured context")
    parser.add_argument("--out", required=True, type=Path, help="A new directory within this worktree's data folder")
    args = parser.parse_args()
    out = args.out.resolve()
    if PROJECT_ROOT / "data" not in out.parents:
        parser.error("The output directory must be inside this worktree's ignored data/ folder.")
    out.mkdir(parents=True, exist_ok=False)
    os.environ["EAI_DOTENV"] = str(out / "no-dotenv")
    os.environ["EAI_LLM_PROVIDER"] = "ollama"
    os.environ["EAI_LLM_MODEL"] = MODEL
    os.environ["EAI_LLM_CONTEXT_WINDOW"] = str(args.context)
    os.environ["OLLAMA_BASE_URL"] = f"http://127.0.0.1:{args.port}/v1"
    os.environ["HF_HUB_OFFLINE"] = "1"
    for key in ("EAI_CONFIG", "EAI_DATA_DIR", "EAI_INDEX_DIR", "DATABASE_URL", "EAI_QDRANT_URL",
                "EAI_CHECKPOINTS", "EAI_MEMORY_STORE"):
        os.environ.pop(key, None)

    cfg = load_settings()
    cfg = replace(cfg, llm=replace(cfg.llm, provider="ollama", model=MODEL, base_url=os.environ["OLLAMA_BASE_URL"]),
                  agents=replace(cfg.agents, checkpoints="memory", control_db=out / "control.db",
                                 approval_key=out / "approval.key", change_desk=out / "desk.db"))
    models = httpx.get(f"http://127.0.0.1:{args.port}/api/tags", timeout=10).json()["models"]
    model = next(item for item in models if item["name"] == MODEL)
    files = freeze()
    write(out / "snapshot.json", {"sha256": files, "model": MODEL, "model_digest": model["digest"],
                                 "arm": "c2", "context": cfg.llm.context_window, "split": args.split})
    rows = []
    for n in range(1, 4 if args.split == "heldout" else 2):
        for source in ("dbt", "wiki"):
            if freeze() != files:
                raise RuntimeError("Frozen inputs changed during evaluation.")
            FILES[source] = HERE / f"{source}-{args.split}.jsonl"
            result = run_answers(cfg, source, split=args.split)
            if {m for row in result["rows"] for m in row.get("served_by", [])} - {MODEL}:
                raise RuntimeError("An unexpected model served an answer.")
            write(out / f"{source}-{n}.json", result)
            rows.append({"source": source, "run": n, "cases": result["cases"], "answered": result["answered"],
                         "passed": (result.get("summary") or {}).get("passed", 0),
                         "passed_with_verifier": sum(bool(r.get("passed") and r.get("verified")) for r in result["rows"])})
            write(out / "summary.json", {"complete": False, "model": MODEL, "runs": rows})
    unchanged = freeze() == files
    complete = unchanged and all(row["answered"] == row["cases"] for row in rows)
    write(out / "summary.json", {"complete": complete, "frozen_inputs_unchanged": unchanged,
                                 "model": MODEL, "runs": rows})
    return int(not complete)


if __name__ == "__main__":
    raise SystemExit(main())
