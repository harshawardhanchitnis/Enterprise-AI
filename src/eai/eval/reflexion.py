"""Phase 5 Reflexion, on the development cases only: a model proposes a lesson from each failed answer,
a person approves or rejects it, and the approved lessons are frozen as the playbook.

- propose: for each failed development answer of the team, one model call proposes a general working rule.
  The proposal goes into the Phase 3 lessons memory as "proposed" (by the user "reflexion"), so it also
  shows in the web app's Memory view. A lesson that repeats one of the case's expected facts is dropped:
  the playbook must teach how to work, not the answers.
- decide: a named person approves or rejects each proposal. Memory refuses an approver who is the proposer.
  Every decision is logged in eval/golden/lesson-decisions.jsonl; a rejected lesson is deleted from memory
  and stays in the log as evidence.
- freeze: the approved lessons are written to eval/golden/playbook.md, which the c2_playbook arm reads.
  It is committed before the first held-out run.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from eai.config import PROJECT_ROOT
from eai.eval import golden
from eai.eval.golden_run import PLAYBOOK, read_rows, run_file

PROMPT = PROJECT_ROOT / "prompts" / "eval" / "reflexion.yaml"
DECISIONS = PROJECT_ROOT / "eval" / "golden" / "lesson-decisions.jsonl"
PROPOSER = "reflexion"


@contextmanager
def open_memory(settings):
    from eai.memory import MemoryService, open_store

    m = settings.memory
    with open_store(m.store) as store:
        yield MemoryService(store, m.window_turns, m.retention_days)


def what_failed(row: dict) -> list[str]:
    out = []
    if row.get("facts_missed"):
        out.append(f"{len(row['facts_missed'])} expected fact(s) were not stated")
    if row.get("numbers") not in (None, 1.0):
        out.append("an expected number was not stated")
    if row.get("cited") is False:
        out.append("no passage from the expected source files was cited")
    if not row.get("refusal"):
        out.append("it said the sources do not hold the answer although they do" if row.get("facts") is not None
                   else "it gave an answer although the sources do not hold one")
    return out


def leaks(lesson: str, case: dict) -> bool:
    """True when the lesson repeats one of the case's expected facts (plain strings of 4+ letters)."""
    low = lesson.lower()
    facts = [a for item in case.get("must_mention") or [] for a in (item if isinstance(item, list) else [item])]
    return any(len(f) >= 4 and not f.startswith("re:") and f.lower() in low for f in facts)


def messages(case: dict, row: dict) -> list[dict]:
    from eai.agents.prompts import AgentPrompt

    # the model is told what kind of thing was missing, never the expected facts themselves
    plan = "\n".join(f"- {s}" for s in row.get("plan") or [])
    cited = ", ".join(sorted(set(row.get("cited_paths") or []))) or "none"
    found = "\n".join(f"- {w}" for w in what_failed(row))
    return [{"role": "system", "content": AgentPrompt.load(PROMPT).system()},
            {"role": "user", "content": f"Question ({case['kind']}): {case['question']}\n\nThe team's plan:\n{plan}\n\n"
                                        f"The team's answer:\n{row['text'][:3000]}\n\nSources it cited: {cited}\n\n"
                                        f"What the automatic check found:\n{found}"}]


def propose(settings, arm: str = "c2", run: int = 1) -> dict:
    """One proposed lesson per failed development answer; identical lessons are proposed once."""
    import asyncio

    from eai.llm.client import LLMUnavailable, make_llm

    cases = {c["id"]: c for c in golden.load_cases(split="dev")}
    failed = [r for r in read_rows(run_file("dev", arm, run)) if not r["passed"] and r["id"] in cases]
    llm = make_llm(settings.llm)
    if llm is None:
        raise RuntimeError("Reflexion needs a model: none is configured.")
    out, stopped = [], None

    async def go():
        nonlocal stopped
        with open_memory(settings) as memory:
            known = {e["text"].lower() for e in memory.lessons()}
            for row in failed:
                case = cases[row["id"]]
                try:
                    text = (await llm.complete(messages(case, row), 0.2, settings.llm.max_tokens)).strip().strip('"')
                except LLMUnavailable as exc:
                    stopped = f"no free model could answer ({str(exc)[:160]})"
                    return
                entry = {"case": row["id"], "failed": what_failed(row), "lesson": text}
                if not text or text.upper().startswith("NONE"):
                    entry["status"] = "no lesson (the model found the answer right)"
                elif leaks(text, case):
                    entry["status"] = "dropped (it repeats an expected fact of the case)"
                elif text.lower() in known:
                    entry["status"] = "already proposed"
                else:
                    try:
                        entry["key"] = memory.propose_lesson(text[:400], PROPOSER)["key"]
                        entry["status"] = "proposed"
                        known.add(text.lower())
                    except ValueError as exc:
                        entry["status"] = f"not usable ({exc})"
                out.append(entry)
                print(f"{row['id']}: {entry['status']}: {text[:140]}", flush=True)

    asyncio.run(go())
    return {"arm": arm, "run": run, "failed_cases": len(failed), "proposals": out, "stopped": stopped}


def pending(settings) -> list[dict]:
    with open_memory(settings) as memory:
        return [e for e in memory.lessons("proposed") if e.get("proposed_by") == PROPOSER]


def decide(settings, key: str, approver: str, approve: bool, reason: str = "") -> dict:
    with open_memory(settings) as memory:
        entry = next((e for e in memory.lessons() if e["key"] == key), None)
        if entry is None:
            raise KeyError(f"No lesson '{key}'.")
        result = memory.decide_lesson(key, approver, approve)
    record = {"key": key, "text": entry["text"], "proposed_by": entry.get("proposed_by"),
              "decision": "approved" if approve else "rejected", "by": approver, "reason": reason,
              "at": datetime.now(UTC).isoformat(timespec="seconds")}
    DECISIONS.parent.mkdir(parents=True, exist_ok=True)
    with DECISIONS.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {**result, "logged": str(DECISIONS)}


def freeze(settings, path: Path = PLAYBOOK) -> dict:
    """Write the playbook from the lessons a person approved. Refuses while proposals wait for a decision."""
    waiting = pending(settings)
    if waiting:
        raise RuntimeError(f"{len(waiting)} proposed lesson(s) still wait for a decision.")
    with open_memory(settings) as memory:
        approved = sorted((e for e in memory.lessons("approved") if e.get("proposed_by") == PROPOSER),
                          key=lambda e: e["key"])
    decisions = [json.loads(line) for line in DECISIONS.read_text(encoding="utf-8").splitlines()] if DECISIONS.exists() else []
    rejected = [d for d in decisions if d["decision"] == "rejected"]
    lines = ["# Reflexion playbook (Phase 5)", "",
             "Lessons proposed by a model from failed development answers; each was approved or rejected by the",
             "reviewer named in `eval/golden/lesson-decisions.jsonl`, with a reason. Frozen before any run of the",
             "`c2_playbook` arm; the held-out cases were not read for it.",
             "The `c2_playbook` arm gives these lines to the team's planner and writer as background.", ""]
    lines += [f"- {e['text']}" for e in approved]
    lines += ["", f"Approved: {len(approved)}. Rejected: {len(rejected)}."]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return {"playbook": str(path), "approved": len(approved), "rejected": len(rejected)}
