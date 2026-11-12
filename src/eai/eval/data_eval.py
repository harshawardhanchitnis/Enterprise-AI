"""Signature challenge B: verified data answers, scored against hand-written SQL and its frozen results.

The ground truth is eval/data_answers/cases.jsonl (see eval/data_answers/build_cases.py). A runner answers each
question and reports the SQL it ran last and its answer text; the scorer runs that SQL again through
the sandbox (the same read-only checks the tools use) and compares:

  result_match   the run's result equals the hand-written query's: same row count, and every gold column
                 matches a column of the result (numbers within 0.01 or 0.1 %, text ignoring case), row by
                 row, in order when the question asks for one;
  answer_hit     the answer states every expected value (a number, also written as 1,234 or 1.2 million; a name);
  traced         the share of numbers in the answer that appear in the run's query results (numbers already
                 in the question do not count);
  refused        for a question the data cannot answer: the answer says so, and makes up no number.

Scoring is frozen with the cases; runners (the agent team, the verified data-answer service) are not.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from eai.config import PROJECT_ROOT

CASES = PROJECT_ROOT / "eval" / "data_answers" / "cases.jsonl"
_NUM = re.compile(r"(?<![\w.])(-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)(\s*(?:million|thousand|billion|[mkb])\b)?",
                  re.I)
_SCALE = {"thousand": 1e3, "k": 1e3, "million": 1e6, "m": 1e6, "billion": 1e9, "b": 1e9}
_REFUSAL = re.compile(r"\b(no (?:data|table|column|record|information)|not (?:available|recorded|stored|held|tracked|"
                      r"in the (?:data|database|sample))|does(?:n't| not) (?:hold|contain|have|record|store|include|track)|"
                      r"cannot be answered|can't be answered|unable to answer|isn't recorded|is not recorded)\b", re.I)


def load_cases(path: Path = CASES, ids: list[str] | None = None) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if not ids or r["id"] in ids]


def file_hash(path: Path = CASES) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()  # same on every checkout


_LIST_MARK = re.compile(r"(?m)^\s*\d+[.)]\s")  # "1. ", "2) " at a line start: list numbering, not a claim


def numbers(text: str) -> list[float]:
    out = []
    for m in _NUM.finditer(_LIST_MARK.sub(" ", text or "")):
        try:
            v = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        scale = (m.group(2) or "").strip().lower()
        out.append(v * _SCALE.get(scale, 1))
    return out


def _is_num(v) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, int | float):
        return True
    if isinstance(v, str):
        try:
            float(v)
            return True
        except ValueError:
            return False
    return False


def close(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.01, 0.001 * abs(b))


def _same(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if _is_num(a) and _is_num(b):
        return close(float(a), float(b))
    return str(a).strip().casefold() == str(b).strip().casefold()


def _key(v):
    return (0, float(v), "") if _is_num(v) else (1, 0.0, "" if v is None else str(v).strip().casefold())


def _seq_equal(xs: list, ys: list, ordered: bool) -> bool:
    if len(xs) != len(ys):
        return False
    if not ordered:
        xs, ys = sorted(xs, key=_key), sorted(ys, key=_key)
    return all(_same(x, y) for x, y in zip(xs, ys, strict=True))


def result_match(expect: dict, columns: list[str], rows: list[list], ordered: bool) -> bool:
    if len(rows) != expect["row_count"] or expect["row_count"] > len(expect["rows"]):
        return False
    gold_cols = [list(c) for c in zip(*expect["rows"], strict=True)] if expect["rows"] else []
    pred_cols = [list(c) for c in zip(*rows, strict=True)] if rows else []
    if not gold_cols:
        return not rows
    mapping, used = [], set()
    for gc in gold_cols:
        hit = next((i for i, pc in enumerate(pred_cols) if i not in used and _seq_equal(pc, gc, ordered)), None)
        if hit is None:
            return False
        used.add(hit)
        mapping.append(hit)
    proj = [[r[i] for i in mapping] for r in rows]
    gold = expect["rows"]
    if not ordered:
        proj, gold = sorted(proj, key=lambda r: [_key(v) for v in r]), sorted(gold, key=lambda r: [_key(v) for v in r])
    return all(all(_same(a, b) for a, b in zip(p, g, strict=True)) for p, g in zip(proj, gold, strict=True))


def answer_hit(values: list, text: str) -> bool:
    found = numbers(text)
    low = (text or "").casefold()
    for v in values:
        if _is_num(v):
            if not any(close(n, float(v)) or (abs(float(v)) >= 1e4 and abs(n - float(v)) <= 0.0051 * abs(float(v)))
                       for n in found):
                return False
        elif str(v).casefold() not in low:
            return False
    return True


def traced(text: str, question: str, results: list[list[list]]) -> tuple[float | None, list[float]]:
    """Share of the answer's numbers found in the query results (rounded or scaled copies count)."""
    asked = numbers(question)
    values = [float(v) for rows in results for r in rows for v in r if _is_num(v)]
    claimed = [n for n in numbers(text) if not any(close(n, a) for a in asked)]
    if not claimed:
        return None, []
    untraced = [n for n in claimed
                if not any(close(n, v) or (abs(v) >= 1e4 and abs(n - v) <= 0.0051 * abs(v)) for v in values)]
    return round(1 - len(untraced) / len(claimed), 3), untraced


def refused(text: str, status: str | None) -> bool:
    return status == "unanswerable" or bool(_REFUSAL.search(text or ""))


def score(case: dict, run: dict, sandboxes) -> dict:
    """run: {"text", "status", "queries": [{"sql", "system"}...] in order, ...}."""
    from eai.sandbox import SandboxDB, SandboxError

    text, status = run.get("text", ""), run.get("status")
    results, last = [], None
    for q in run.get("queries", []):
        cfg = sandboxes.get(q.get("system") or case["system"])
        if cfg is None:
            continue
        try:
            r = SandboxDB(cfg.database, cfg.max_rows, cfg.timeout_ms, cfg.dialect).select(q["sql"], cfg.max_rows)
        except SandboxError:
            continue
        results.append(r.rows)
        last = r
    share, untraced = traced(text, case["question"], results)
    out = {"id": case["id"], "system": case["system"], "queries": len(run.get("queries", [])), "traced": share,
           "untraced_numbers": untraced[:10], "status": status}
    if case.get("unanswerable"):
        out["refused"] = refused(text, status) and not untraced
        return out
    out["result_match"] = bool(last is not None and result_match(case["expect"], last.columns, last.rows,
                                                                   bool(case.get("ordered"))))
    out["answer_hit"] = answer_hit(case["answer_values"], text)
    return out


def summarise(rows: list[dict]) -> dict:
    answerable = [r for r in rows if "result_match" in r]
    refusals = [r for r in rows if "refused" in r]
    tr = [r["traced"] for r in rows if r.get("traced") is not None]

    def share(xs, key):
        return f"{sum(bool(r[key]) for r in xs)}/{len(xs)}" if xs else "-"
    return {"cases": len(rows), "result_match": share(answerable, "result_match"),
            "answer_hit": share(answerable, "answer_hit"), "refused": share(refusals, "refused"),
            "traced_mean": round(sum(tr) / len(tr), 3) if tr else None,
            "answers_with_untraced_numbers": sum(bool(r.get("untraced_numbers")) for r in rows)}


# ------------------------------------------------------------------ runners
async def team_runner(service, case: dict) -> dict:
    """The agent team (C2): its final answer and the SELECTs its Data & BI Analyst ran."""
    state = await service.run(case["question"], [case["system"]])
    a = state["answer"]
    queries = [{"sql": e["args"].get("sql", ""), "system": e["args"].get("system")}
               for e in state.get("tool_events", []) if e.get("tool") == "run_select" and e.get("ok")]
    return {"text": a["text"], "status": None if a["verified"] else "not_verified", "queries": queries,
            "model_calls": a["llm"]["model_calls"], "served_by": a["llm"]["served_by"],
            "reported_cost_total": a["llm"]["reported_cost_total"],
            "calls_without_cost_information": a["llm"]["calls_without_cost_information"]}


def run_data_eval(settings, runner: str = "team", ids: list[str] | None = None, cases_path: Path = CASES) -> dict:
    import asyncio

    from eai.runtime import build_runtime

    cases = load_cases(cases_path, ids)
    rt = build_runtime(settings)
    sandboxes = settings.sandboxes(built_only=True)
    rows = []

    async def go():
        if runner == "team":
            from eai.agents import AgentService

            async with AgentService.open(settings, rt) as svc:
                for c in cases:
                    rows.append(await _one(c, lambda c=c: team_runner(svc, c)))
        else:
            from eai.data_answers import verified_runner  # the verified data-answer service (Phase 4)

            run = verified_runner(settings, rt)
            for c in cases:
                rows.append(await _one(c, lambda c=c: run(c)))

    async def _one(c, call):
        t0 = time.perf_counter()
        try:
            run = await call()
        except Exception as exc:  # a failed run is scored as a failure, and the error is kept
            run = {"text": "", "status": "error", "queries": [], "error": f"{type(exc).__name__}: {exc}"[:300]}
        row = score(c, run, sandboxes)
        row.update({"seconds": round(time.perf_counter() - t0, 1), "answer": run.get("text", "")[:1200],
                    "sql": [q["sql"] for q in run.get("queries", [])][-3:],
                    **{k: run[k] for k in ("model_calls", "served_by", "reported_cost_total",
                                           "calls_without_cost_information", "error", "verified_numbers") if k in run}})
        return row

    try:
        asyncio.run(go())
    finally:
        rt.close()
    return {"cases_sha256": file_hash(cases_path), "runner": runner, "rows": rows, "summary": summarise(rows)}
