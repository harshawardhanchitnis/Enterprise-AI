"""Checks citations in code: every handle must map to a passage we actually supplied."""

from __future__ import annotations

import re

from eai.models import Passage

HANDLE = re.compile(r"\[S(\d+)\]")
# Models also group handles: [S2, S4] or [S2; S4]. Each one is checked like a single handle.
GROUP = re.compile(r"\[\s*(S\d+(?:\s*[,;]\s*S\d+)*)\s*\]")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


def handles_in(text: str) -> list[str]:
    """Every handle cited in the text, in order of first appearance."""
    found: list[str] = []
    for m in GROUP.finditer(text or ""):
        for h in re.split(r"\s*[,;]\s*", m.group(1)):
            if h not in found:
                found.append(h)
    return found


def check_citations(answer: str, handles: dict[str, Passage]) -> dict:
    found = handles_in(answer)
    cited = [{"handle": h, "passage_id": handles[h].id, "symbol": handles[h].symbol, "path": handles[h].path,
              "start_line": handles[h].start_line, "end_line": handles[h].end_line, "layer": handles[h].layer}
             for h in found if h in handles]
    unknown = [h for h in found if h not in handles]

    claims = [s for s in _SENTENCE.split(answer)
              if len(s.strip()) >= 25 and not s.strip().lower().startswith(("sources", "no language model"))]
    cited_claims = [s for s in claims if GROUP.search(s)]
    coverage = round(len(cited_claims) / len(claims), 3) if claims else 0.0
    return {"cited": cited, "unknown": unknown, "claims": len(claims), "cited_claims": len(cited_claims),
            "coverage": coverage, "valid": not unknown}
