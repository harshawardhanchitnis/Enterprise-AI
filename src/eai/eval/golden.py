"""Phase 5 golden set: the case format and the checker code (written before any case or run).

Cases live in eval/golden/cases.jsonl, one JSON object per line:

  id            "G001"
  split         "dev" (the tuner may read and tune on it) or "heldout" (run only at the end)
  system        "petclinic" | "wideworldimporters"
  kind          code | data | impact | bi | etl | api | unanswerable
  question      the question, in plain English
  must_mention  facts the answer must state: each a string, or a list of alternatives (any one counts)
  numbers       numbers the answer must state (rounded copies count, as in Phase 4)
  must_cite     file paths (or path fragments); the answer must cite a passage from at least one of them
  refuse        true when the right answer is that the estate does not hold it
  reference     a short reference answer, for the judge and for people
  evidence      where each expected fact is, as "path:line" (for audit; not used in scoring)

An answer is scored from a uniform record, whatever produced it (C0, the single agent or the team):

  text          the answer
  cited_paths   the file paths of the passages it cited
  cited_text    the text of the evidence it cited (passages, query results, graph walks)

The checker, in code:
  facts      share of must_mention items stated (case-insensitive; alternatives count once)
  numbers    share of expected numbers stated
  cited      whether a passage from a must_cite file is cited (None when the case names none)
  refusal    whether it refused exactly when it should
  grounded   share of the answer's numbers found in its cited evidence (numbers in the question excluded)
  passed     facts and numbers all stated, cited (when asked), refusal right
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from eai.config import PROJECT_ROOT
from eai.eval.data_eval import close, numbers

CASES = PROJECT_ROOT / "eval" / "golden" / "cases.jsonl"
# Ways an answer says the estate does not hold what was asked (wider than Phase 4's list, which is frozen).
_REFUSAL = re.compile(
    r"\b(no (?:data|table|column|record|field|information|price|cost|such)\w*|not (?:available|recorded|stored|held|"
    r"tracked|defined|specified|modelled|modeled|captured|kept|present|included|in the (?:data|database|sample|estate|"
    r"spec|code|sources?))|does(?:n't| not) (?:hold|contain|have|record|store|include|track|define|specify|model|"
    r"capture|keep|mention|list|exist)|do(?:n't| not) (?:hold|contain|have|record|store|include|track|exist)|"
    r"(?:cannot|can't|unable to) (?:be )?(?:answer|determine|find|tell|count|work out)\w*|there is no|there are no|"
    r"(?:has|have|holds|hold) no|could(?:n't| not) find|nothing in the|does(?:n't| not) say|"
    r"is not (?:recorded|stored|available|defined)|isn't (?:recorded|stored|available|defined))\b", re.I)


def refused(text: str, status: str | None = None) -> bool:
    return status == "unanswerable" or bool(_REFUSAL.search(text or ""))


KINDS = ("code", "data", "impact", "bi", "etl", "api", "unanswerable")


def load_cases(path: Path = CASES, split: str | None = None, ids: list[str] | None = None) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if (split is None or r["split"] == split) and (not ids or r["id"] in ids)]


def file_hash(path: Path = CASES) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def validate(case: dict) -> list[str]:
    """Problems with a case's form (not its truth, which is checked against the sources separately)."""
    problems = []
    for key in ("id", "split", "system", "kind", "question", "reference"):
        if not case.get(key):
            problems.append(f"{case.get('id', '?')}: missing {key}")
    if case.get("split") not in ("dev", "heldout"):
        problems.append(f"{case.get('id')}: split must be dev or heldout")
    if case.get("kind") not in KINDS:
        problems.append(f"{case.get('id')}: unknown kind {case.get('kind')}")
    if case.get("refuse"):
        if case.get("must_mention") or case.get("numbers"):
            problems.append(f"{case.get('id')}: a refusal case expects no facts or numbers")
    elif not (case.get("must_mention") or case.get("numbers")):
        problems.append(f"{case.get('id')}: an answerable case needs facts or numbers to check")
    if not case.get("refuse") and not case.get("evidence"):
        problems.append(f"{case.get('id')}: no evidence for its expected facts")
    return problems


def _mentioned(item, low: str) -> bool:
    """An item is a string, or a list of alternatives. A plain string matches as a substring, ignoring case;
    "re:<pattern>" is a regular expression (ignoring case), for whole words: "re:\\bMax\\b" is the pet, not MAX()."""
    alts = item if isinstance(item, list) else [item]
    return any(re.search(a[3:], low, re.I) if str(a).startswith("re:") else str(a).lower() in low for a in alts)


def _number_stated(v: float, found: list[float]) -> bool:
    return any(close(n, v) or (abs(v) >= 1e4 and abs(n - v) <= 0.0051 * abs(v)) for n in found)


def check(case: dict, answer: dict) -> dict:
    text = answer.get("text") or ""
    low = text.lower()
    facts = case.get("must_mention") or []
    nums = case.get("numbers") or []
    said = numbers(text)
    out: dict = {"id": case["id"], "kind": case["kind"], "split": case["split"]}
    out["facts"] = round(sum(_mentioned(f, low) for f in facts) / len(facts), 3) if facts else None
    out["facts_missed"] = [f for f in facts if not _mentioned(f, low)]
    out["numbers"] = round(sum(_number_stated(float(v), said) for v in nums) / len(nums), 3) if nums else None
    want = case.get("must_cite") or []
    cited = [p.replace("\\", "/") for p in answer.get("cited_paths") or []]
    out["cited"] = any(w in p for w in want for p in cited) if want else None
    gave_up = refused(text, answer.get("status"))
    if case.get("refuse"):  # must say the estate does not hold it, and must not invent the answer
        out["refusal"] = gave_up
    else:  # a negative sentence in an answer that states the facts is not a refusal ("it has no visuals")
        out["refusal"] = not gave_up or (out["facts"] in (None, 1.0) and out["numbers"] in (None, 1.0))
    asked = numbers(case["question"])
    evidence_numbers = numbers(" ".join(answer.get("cited_text") or []))
    claimed = [n for n in said if not any(close(n, a) for a in asked)]
    grounded = [n for n in claimed if any(close(n, e) or (abs(e) >= 1e4 and abs(n - e) <= 0.0051 * abs(e))
                                          for e in evidence_numbers)]
    out["grounded"] = round(len(grounded) / len(claimed), 3) if claimed else None
    out["passed"] = bool(out["refusal"] and (out["facts"] in (None, 1.0)) and (out["numbers"] in (None, 1.0))
                         and out["cited"] is not False)
    return out


def summarise(rows: list[dict]) -> dict:
    def mean(key, xs):
        vals = [r[key] for r in xs if r.get(key) is not None]
        return round(sum(vals) / len(vals), 3) if vals else None
    by_kind = {}
    for kind in KINDS:
        xs = [r for r in rows if r["kind"] == kind]
        if xs:
            by_kind[kind] = {"cases": len(xs), "passed": sum(r["passed"] for r in xs), "facts": mean("facts", xs)}
    return {"cases": len(rows), "passed": sum(r["passed"] for r in rows), "facts": mean("facts", rows),
            "numbers": mean("numbers", rows), "cited": f"{sum(r['cited'] is True for r in rows)}/"
                                                       f"{sum(r['cited'] is not None for r in rows)}",
            "refusal": f"{sum(r['refusal'] for r in rows)}/{len(rows)}", "grounded": mean("grounded", rows),
            # names in backticks that the graph and the cited excerpts both lack (eai.answer.names); older runs lack it
            "answers_with_unknown_names": f"{sum(bool(r.get('unknown_names')) for r in rows)}/"
                                          f"{sum('unknown_names' in r for r in rows)}",
            # made-up claims per answer: unknown names + untraced numbers + unconfirmed links (eai.answer.checks)
            "made_up_claims_per_answer": mean("count", [r["made_up"] for r in rows if r.get("made_up")]),
            "answers_with_made_up_claims": f"{sum(bool((r.get('made_up') or {}).get('count')) for r in rows)}/"
                                           f"{sum('made_up' in r for r in rows)}",
            "by_kind": by_kind}
