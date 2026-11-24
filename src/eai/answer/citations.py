"""Checks citations in code: every handle must map to a passage we actually supplied."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from eai.models import Passage

log = logging.getLogger(__name__)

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


def _salvage(raw: str) -> dict:
    """A verdict cut off by the output limit: keep the verdict and every problem string that was completed."""
    verdict = re.search(r'"supported"\s*:\s*(true|false)', raw or "")
    if not verdict:
        return {}
    tail = raw[raw.find('"problems"'):] if '"problems"' in raw else ""
    problems = [m.encode().decode("unicode_escape", "ignore") if "\\" in m else m
                for m in re.findall(r'"((?:[^"\\]|\\.){12,})"', tail)]
    return {"supported": verdict[1] == "true", "problems": problems}


# A finding that takes itself back: "...which supports the claim rather than contradicting it", "...which is
# consistent; however...", "(which is correct) yet...". Small local models write these often; none is a problem.
_RETRACTED = re.compile(
    r"\b(?:which|this|that|it)\s+(?:supports|confirms|matches)\s+(?:the|this)\s+claim"
    r"|\bwhich is (?:correct|consistent|supported|accurate)\b|\(which is (?:correct|consistent|supported|accurate)\)"
    r"|(?<!not )(?<!n't )\b(?:is|are) (?:fully |correctly )?supported\b(?! by)|\bis consistent\b"
    r"|\b(?:the )?excerpt (?:confirms|supports) (?:this|the claim|it)\b|\bsupporting the claim\b"
    r"|\bwhile supported\b|\bconfirms this (?:logic|claim|with)\b", re.I)
# An omission is not an unsupported claim: "...which is not mentioned in the draft".
_OMISSION = re.compile(r"\bnot mentioned in the draft\b|\bthe draft (?:does not|doesn't) mention\b", re.I)
# The reviewer thinking aloud: "This is supported. Wait, re-reading the constraints: ..."
_SELF_TALK = re.compile(r"\b(?:wait|re-?reading|let me|on second thought|hmm)\b[,.:]?", re.I)


def _finding(text: str) -> str:
    """The finding with any thinking aloud cut off, or "" when what is left is not a problem."""
    talk = _SELF_TALK.search(text)
    if talk:
        text = text[:talk.start()].rstrip(" ,;:-")
    if len(text) < 20 or _RETRACTED.search(text) or _OMISSION.search(text):
        return ""
    return text


def _problem_text(problem) -> str:
    """A reviewer finding as one line. Local models sometimes return {claim, handle, reasoning} objects, and list
    claims they found supported too: those are not problems."""
    if isinstance(problem, str):
        return _finding(problem.strip())
    if not isinstance(problem, dict):
        return ""
    reason = str(problem.get("reasoning") or problem.get("problem") or problem.get("reason") or "").strip()
    if problem.get("supported") is True or (re.search(r"\b(?:is|are|fully) supported\b", reason, re.I)
                                            and not re.search(r"\b(?:not|un|partially|partly)\s*supported\b", reason, re.I)):
        return ""
    claim = str(problem.get("claim") or "").strip()
    handle = str(problem.get("handle") or "").strip()
    return " ".join(x for x in [f"{handle}:" if handle else "", f"“{claim}”" if claim else "", reason] if x)


async def review_support(answer: str, citations: dict, visible: dict[str, str], llm, prompt: Path,
                         max_tokens: int = 700) -> dict:
    from eai.agents.prompts import AgentPrompt
    from eai.agents.state import json_object
    from eai.llm.client import LLMUnavailable

    cited = {c["handle"]: visible[c["handle"]] for c in citations["cited"] if c["handle"] in visible}
    if citations["unknown"]:
        return {"status": "unsupported", "problems": ["The answer cites handles that were not supplied to the model."]}
    if not cited or not callable(complete := getattr(llm, "complete", None)):
        log.warning("source review skipped: %s", "no cited excerpt was shown to the model" if not cited else "no complete()")
        return {"status": "unchecked", "problems": []}
    excerpts = "\n\n".join(f"[{handle}]\n<<<\n{text}\n>>>" for handle, text in cited.items())
    messages = [{"role": "system", "content": AgentPrompt.load(prompt).system()},
                {"role": "user", "content": f"Draft:\n{answer}\n\nEvidence it cites:\n{excerpts}"}]
    raw = ""
    try:
        raw = await complete(messages, temperature=0, max_tokens=max_tokens)
        result = json_object(raw) or _salvage(raw)
    except LLMUnavailable as exc:
        log.warning("source review unavailable: %s", exc)
        result = {}
    problems = result.get("problems")
    supported = result.get("supported")
    if not isinstance(supported, bool) or not isinstance(problems, list):
        log.warning("source review gave no usable verdict: %r", (raw or "")[:300])
        return {"status": "unchecked", "problems": []}
    issues = [p[:400] for p in (_problem_text(p) for p in problems) if p][:8]
    # The verdict follows the specific problems: a reviewer that only listed supported claims found none.
    return {"status": "unsupported" if issues else "supported", "problems": issues}
