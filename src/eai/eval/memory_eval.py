"""Memory on vs off (Phase 3): the same questions, once with what memory would hold and once without.

Each scenario in eval/memory/scenarios.jsonl sets up what memory holds (earlier turns, a profile, approved
glossary entries or lessons), then asks one question twice:
  off   the question alone: no earlier turns, no profile, all systems;
  on    with the memory context the API would build (eai.memory.MemoryService.context), its search terms,
        its background block, and the profile's default system.
Retrieval is scored without a model (does an expected marker appear in the top passages; for a profile,
how many top passages come from the user's system). With --answers, each scenario also gets two answers
from the free model chain and the answer is checked for an expected marker.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from eai.config import PROJECT_ROOT, Settings

SCENARIOS = PROJECT_ROOT / "eval" / "memory" / "scenarios.jsonl"
USER, APPROVER = "eval-user", "eval-approver"


def load_scenarios(path: Path = SCENARIOS) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def prepare(scenario: dict, window_turns: int = 3):
    """A fresh in-memory MemoryService holding what the scenario says, and the conversation ID."""
    from langgraph.store.memory import InMemoryStore

    from eai.memory import MemoryService

    mem = MemoryService(InMemoryStore(), window_turns=window_turns)
    conv = mem.new_conversation()
    for turn in scenario.get("turns", []):
        mem.remember_turn(USER, conv, turn["q"], turn["a"])
    if scenario.get("profile"):
        mem.set_profile(USER, **scenario["profile"])
    for g in scenario.get("glossary", []):
        mem.decide_term(mem.propose_term(g["term"], g["meaning"], USER)["key"], APPROVER)
    for text in scenario.get("lessons", []):
        mem.decide_lesson(mem.propose_lesson(text, USER)["key"], APPROVER)
    return mem, conv


def _hit(markers: list[str], texts: list[str]) -> bool:
    low = [t.lower() for t in texts]
    return any(m.lower() in t for m in markers for t in low)


async def _ask(answers, question: str, memory, sources) -> tuple[dict, dict]:
    retrieval, done = {}, {}
    async for name, payload in answers.stream(question, None, None, None, sources, None, memory=memory):
        if name == "retrieval":
            retrieval = payload
        elif name == "done":
            done = payload
    return retrieval, done


def score(scenario: dict, retrieval: dict, done: dict, systems: dict[str, list[str]], with_answer: bool) -> dict:
    passages = retrieval.get("passages", [])
    texts = [f"{p['symbol']} {p['path']} {p['excerpt']}" for p in passages]
    out = {"retrieval_hit": _hit(scenario["expect_retrieval"], texts), "top": [p["symbol"] for p in passages[:3]]}
    if scenario.get("expect_system"):
        own = set(systems.get(scenario["expect_system"], []))
        out["in_system"] = f"{sum(p['source'] in own for p in passages)}/{len(passages)}"
    if with_answer:
        out["answer_hit"] = _hit(scenario["expect_answer"], [done.get("final_text", "")])
        out["model"] = (done.get("llm_call") or {}).get("model") or done.get("model")
        out["cost"] = (done.get("llm_call") or {}).get("cost")
    return out


def run_memory_eval(settings: Settings, with_answers: bool = False, ids: list[str] | None = None, rt=None) -> dict:
    """rt: an open eai.runtime.Runtime to reuse (it is left open); by default one is built and closed."""
    from eai.runtime import build_runtime

    own = rt is None
    rt = rt or build_runtime(settings, llm="config" if with_answers else None)
    systems = settings.systems()
    rows = []

    async def run_all():  # one event loop for every call: the model client's connections belong to it
        for sc in load_scenarios():
            if ids and sc["id"] not in ids:
                continue
            mem, conv = prepare(sc, settings.memory.window_turns)
            ctx = mem.context(USER, sc["question"], conv)
            default = ctx.profile.get("default_system")
            sources = set(systems[default]) if default in systems else None
            off_r, off_d = await _ask(rt.answers, sc["question"], None, None)
            on_r, on_d = await _ask(rt.answers, sc["question"], ctx, sources)
            rows.append({"id": sc["id"], "kind": sc["kind"], "question": sc["question"],
                         "memory_used": ctx.used(),
                         "off": score(sc, off_r, off_d, systems, with_answers),
                         "on": score(sc, on_r, on_d, systems, with_answers),
                         **({"answers": {"off": off_d.get("final_text", "")[:600],
                                         "on": on_d.get("final_text", "")[:600]}} if with_answers else {})})
    try:
        asyncio.run(run_all())
    finally:
        if own:
            rt.close()

    def count(side: str, key: str) -> str:
        scored = [r for r in rows if key in r[side]]
        return f"{sum(bool(r[side][key]) for r in scored)}/{len(scored)}" if scored else "-"

    summary = {"scenarios": len(rows),
               "retrieval_hit": {"off": count("off", "retrieval_hit"), "on": count("on", "retrieval_hit")},
               "answer_hit": {"off": count("off", "answer_hit"), "on": count("on", "answer_hit")},
               "costs_reported": sorted({str(r[s].get("cost")) for r in rows for s in ("off", "on") if "cost" in r[s]})}
    return {"summary": summary, "rows": rows, "answers": with_answers}
