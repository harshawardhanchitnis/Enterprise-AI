"""Check a file of draft test cases before it is handed in or frozen.

    python scripts/check_cases.py path/to/new-cases.jsonl

Standalone (standard library only), so a question writer can run it without installing the project. It checks:

  form        the fields and rules that eai.eval.golden.validate applies to every case;
  ids         unique, and not already used by an existing set;
  systems     one of the systems in config/settings.yaml;
  files       every must_cite fragment and every evidence path names a file that exists in the project;
  duplicates  no question repeats (word for word, ignoring case and punctuation) one already in a set.

It does not check that a case is true: that is done by reading the sources.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KINDS = ("code", "data", "impact", "bi", "etl", "api", "unanswerable")
EXISTING = [ROOT / "eval" / "golden" / name for name in ("cases.jsonl", "heldout-v2.jsonl", "gemini-flash-lite-new.jsonl")]
SKIP_DIRS = {".git", ".venv", "node_modules", ".angular", "dist", "__pycache__", "index", "reports"}


def systems() -> set[str]:
    text = (ROOT / "config" / "settings.yaml").read_text(encoding="utf-8")
    return set(re.findall(r"^\s+system:\s*([a-z0-9_-]+)\s*$", text, re.M))


def all_files() -> list[str]:
    out = []
    for p in ROOT.rglob("*"):
        if p.is_file() and not (SKIP_DIRS & set(p.relative_to(ROOT).parts)):
            out.append(p.relative_to(ROOT).as_posix())
    return out


def norm(q: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", q.lower()).split())


def form(case: dict) -> list[str]:
    """The same rules as eai.eval.golden.validate."""
    cid, problems = case.get("id", "?"), []
    for key in ("id", "split", "system", "kind", "question", "reference"):
        if not case.get(key):
            problems.append(f"{cid}: missing {key}")
    if case.get("split") not in ("dev", "heldout"):
        problems.append(f"{cid}: split must be dev or heldout")
    if case.get("kind") not in KINDS:
        problems.append(f"{cid}: unknown kind {case.get('kind')}")
    if case.get("refuse"):
        if case.get("must_mention") or case.get("numbers"):
            problems.append(f"{cid}: a refusal case expects no facts or numbers")
    elif not (case.get("must_mention") or case.get("numbers")):
        problems.append(f"{cid}: an answerable case needs facts or numbers to check")
    if not case.get("refuse") and not case.get("evidence"):
        problems.append(f"{cid}: no evidence for its expected facts")
    if case.get("kind") == "unanswerable" and not case.get("refuse"):
        problems.append(f"{cid}: an unanswerable case needs refuse: true")
    return problems


def main(path: str) -> int:
    rows = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                print(f"line {n}: not valid JSON ({exc})")
                return 1
    known_systems, files = systems(), all_files()
    old = [json.loads(line) for p in EXISTING if p.exists()
           for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    old_ids, old_questions = {r["id"] for r in old}, {norm(r["question"]) for r in old}
    problems, seen = [], set()
    for case in rows:
        cid = case.get("id", "?")
        problems += form(case)
        if cid in seen or cid in old_ids:
            problems.append(f"{cid}: id already used")
        seen.add(cid)
        if case.get("system") not in known_systems:
            problems.append(f"{cid}: unknown system {case.get('system')} (known: {', '.join(sorted(known_systems))})")
        if norm(case.get("question", "")) in old_questions:
            problems.append(f"{cid}: the same question is already in an existing set")
        for frag in case.get("must_cite") or []:
            if not any(frag.replace("\\", "/") in f for f in files):
                problems.append(f"{cid}: must_cite '{frag}' matches no file in the project")
        for ev in case.get("evidence") or []:
            target = re.split(r"\s+\(|#|:(?=\d)", ev.replace("\\", "/"), maxsplit=1)[0].strip()
            if target and not any(f.endswith(target) or target in f for f in files):
                problems.append(f"{cid}: evidence path '{target}' matches no file in the project")
    kinds = {}
    for case in rows:
        kinds[case.get("kind")] = kinds.get(case.get("kind"), 0) + 1
    by_system = {}
    for case in rows:
        by_system[case.get("system")] = by_system.get(case.get("system"), 0) + 1
    print(f"{len(rows)} cases. Kinds: {kinds}. Systems: {by_system}.")
    print("\n".join(problems) if problems else "No problems found.")
    return 1 if problems else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
