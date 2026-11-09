"""Live checks of the baseline C0 with a free OpenRouter model.

* ``select_models``: the same few questions, put to several candidate free models through the
  non-streaming path, so the pinned model is chosen on evidence (citation validity, answers) and not on
  size or reputation.
* ``c0_check``: the Phase 1 gate. Questions go through the real chat path (retrieve, prompt, stream);
  each answer's citations are checked in code, and the report keeps the cited passages next to the
  answer so a person can judge whether they support it.

Both read the key's usage counters before and after, so zero spend is shown, not assumed. The material
sent to the model is the public demo estate only (no client code), and the API key is never printed.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path

from eai.answer.citations import check_citations
from eai.answer.prompt import build_messages
from eai.eval.retrieval import load_queries
from eai.llm.free_only import FreeModelError, key_usage

# Public demo-estate questions across code, data, ETL and BI (ids from eval/retrieval_queries.jsonl).
DEFAULT_QUESTIONS = ["r01", "r12", "r35", "r09", "r42", "r43", "r46", "r23"]


def _key() -> str:
    """The OpenRouter key, used only to read the key's usage counters before and after a run."""
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise FreeModelError("OPENROUTER_API_KEY is not set (add it to .env); the live check cannot run.")
    return key


def _usage_snapshot(key: str) -> dict:
    try:
        return key_usage(key)
    except Exception as exc:  # report it; never guess
        return {"error": f"could not read key usage ({type(exc).__name__})"}


def _spend(before: dict, after: dict) -> dict:
    out = {"before": before, "after": after}
    try:
        out["credits_used_during_run"] = round(float(after["usage"]) - float(before["usage"]), 10)
    except (KeyError, TypeError, ValueError):
        out["credits_used_during_run"] = None  # unknown: do not claim zero
    return out


def _citation_view(answer: str, handles: dict) -> dict:
    check = check_citations(answer, handles)
    cited = sorted({c["handle"] for c in check["cited"]})
    return {"valid": check["valid"], "unknown_handles": check["unknown"], "coverage": check["coverage"],
            "claims": check["claims"], "cited_claims": check["cited_claims"],
            "cited_passages": {h: {"id": handles[h].id, "symbol": handles[h].symbol,
                                   "excerpt": handles[h].text[:600]} for h in cited if h in handles}}


async def _ask(llm, settings, runtime, question: str, stream: bool) -> dict:
    result = runtime.retriever.search(question)
    handles = {f"S{i}": h.passage for i, h in enumerate(result.hits, start=1)}
    messages = build_messages(runtime.answers.template, question, handles, None, settings.llm.context_window)
    t0 = time.perf_counter()
    if stream:
        answer = "".join([t async for t in llm.stream(messages, settings.llm.temperature, settings.llm.max_tokens)])
    else:
        answer = await llm.complete(messages, settings.llm.temperature, settings.llm.max_tokens)
    return {"question": question, "answer": answer.strip(), "seconds": round(time.perf_counter() - t0, 1),
            "truncated": bool(llm.last_call.get("truncated")), "llm_call": dict(llm.last_call),
            **_citation_view(answer, handles)}


async def _ask_all(llm, settings, runtime, questions: list[str], stream: bool) -> list[dict]:
    """All questions in one event loop: the async HTTP client keeps connections bound to its loop, so one
    asyncio.run per question would hand later questions a connection from a closed loop."""
    from eai.llm.client import LLMUnavailable

    answers = []
    for q in questions:
        try:
            answers.append(await _ask(llm, settings, runtime, q, stream))
        except LLMUnavailable as exc:
            answers.append({"question": q, "error": str(exc)})
    return answers


def _questions(ids: list[str], queries_file: Path) -> list[str]:
    by_id = {q.id: q.query for q in load_queries(queries_file)}
    return [by_id[i] for i in ids]


def select_models(runtime, candidates: list[str], question_ids: list[str], queries_file: Path) -> dict:
    from eai.llm.client import PROVIDERS_WITH_KEYS, make_member, parse_chain

    settings, key = runtime.settings, _key()
    questions = _questions(question_ids, queries_file)
    before = _usage_snapshot(key)
    rows = []
    for model in candidates:  # each candidate alone, no fallbacks: the comparison must be about that model
        entry = model if model.split(":", 1)[0] in PROVIDERS_WITH_KEYS else f"openrouter:{model}"
        try:
            (provider, model_id), = parse_chain([entry])  # openrouter/free is refused: it is not one model
            member_key = os.environ.get(PROVIDERS_WITH_KEYS[provider], "").strip()
            if not member_key:
                raise FreeModelError(f"{PROVIDERS_WITH_KEYS[provider]} is not set.")
            llm = make_member(provider, model_id, member_key, settings.llm.retry_attempts)
        except (FreeModelError, KeyError) as exc:
            rows.append({"model": entry, "refused": str(exc)})
            continue
        answers = asyncio.run(_ask_all(llm, settings, runtime, questions, stream=False))
        ok = [a for a in answers if "error" not in a]
        rows.append({"model": entry, "answered": len(ok), "of": len(questions),
                     "all_citations_valid": sum(a["valid"] for a in ok),
                     "truncated": sum(a["truncated"] for a in ok),
                     "mean_coverage": round(sum(a["coverage"] for a in ok) / len(ok), 3) if ok else None,
                     "mean_seconds": round(sum(a["seconds"] for a in ok) / len(ok), 1) if ok else None,
                     "answers": answers})
    return {"run_at": datetime.now(UTC).isoformat(timespec="seconds"), "path": "non-streaming",
            "questions": question_ids, "candidates": rows, "spend": _spend(before, _usage_snapshot(key))}


def c0_check(runtime, question_ids: list[str], queries_file: Path) -> dict:
    """The gate check through the streaming chat path, with the pinned model and the configured fallbacks."""
    llm = runtime.answers.llm
    if llm is None or not hasattr(llm, "last_call"):
        raise FreeModelError("No free OpenRouter model is configured (provider openrouter and OPENROUTER_API_KEY).")
    key = _key()
    questions = _questions(question_ids, queries_file)
    before = _usage_snapshot(key)
    answers = asyncio.run(_ask_all(llm, runtime.settings, runtime, questions, stream=True))
    ok = [a for a in answers if "error" not in a]
    return {"run_at": datetime.now(UTC).isoformat(timespec="seconds"), "path": "streaming",
            "pinned_model": llm.name, "questions": question_ids,
            "answered": len(ok), "all_citations_valid": sum(a["valid"] for a in ok), "of": len(answers),
            "truncated": sum(a["truncated"] for a in ok),
            "mean_coverage": round(sum(a["coverage"] for a in ok) / len(ok), 3) if ok else None,
            "served_by": sorted({a["llm_call"].get("served_by") or "?" for a in ok}),
            "reported_costs": [a["llm_call"].get("usage", {}).get("cost") if a["llm_call"].get("usage") else None
                               for a in ok],
            "answers": answers, "spend": _spend(before, _usage_snapshot(key))}


def write_report(report: dict, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return path
