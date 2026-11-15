"""Checks citations in code: every handle must map to a passage we actually supplied."""

from __future__ import annotations

import re

from eai.models import Passage

HANDLE = re.compile(r"\[S(\d+)\]")
# Models also group handles: [S2, S4] or [S2; S4]. Each one is checked like a single handle.
GROUP = re.compile(r"\[\s*(S\d+(?:\s*[,;]\s*S\d+)*)\s*\]")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_FENCE = re.compile(r"(?ms)^[ \t]*(?P<fence>`{3,}|~{3,})[^\n]*\n.*?^[ \t]*(?P=fence)[ \t]*$")


def handles_in(text: str) -> list[str]:
    """Every handle cited in the text, in order of first appearance."""
    found: list[str] = []
    for m in GROUP.finditer(text or ""):
        for h in re.split(r"\s*[,;]\s*", m.group(1)):
            if h not in found:
                found.append(h)
    return found


def check_citations(answer: str, handles: dict[str, Passage]) -> dict:
    def code_claim(match):
        before = answer[:match.start()].rstrip().splitlines()
        after = answer[match.end():].lstrip().splitlines()
        attribution = (before[-1] if before else '') + ' ' + (after[0] if after else '')
        cites = handles_in(attribution)
        return ('Reproduced source code excerpt ' + ''.join(f'[{h}]' for h in cites) + '.') if cites else (
            'An unattributed source code block was included.')

    # A reproduced block is one attributed unit, not dozens of prose claims. Literal
    # strings such as "[S99]" inside source code are data, not evidence handles.
    prose = _FENCE.sub(code_claim, answer)
    found = handles_in(prose)
    cited = [{"handle": h, "passage_id": handles[h].id, "symbol": handles[h].symbol, "path": handles[h].path,
              "start_line": handles[h].start_line, "end_line": handles[h].end_line, "layer": handles[h].layer}
             for h in found if h in handles]
    unknown = [h for h in found if h not in handles]

    claims = [s for s in _SENTENCE.split(prose)
              if len(s.strip()) >= 25 and not s.strip().lower().startswith(("sources", "no language model"))]
    cited_claims = [s for s in claims if GROUP.search(s)]
    coverage = round(len(cited_claims) / len(claims), 3) if claims else 0.0
    return {"cited": cited, "unknown": unknown, "claims": len(claims), "cited_claims": len(cited_claims),
            "coverage": coverage, "valid": not unknown}
