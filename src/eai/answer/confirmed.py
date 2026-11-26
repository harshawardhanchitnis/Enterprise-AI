"""What is left of a draft once the claims its checks could not confirm are taken out.

When the verifier's last word on a draft is "not supported", the whole draft used to be withheld, even
when most of it was right and cited. Here only the parts that failed a check are removed:
- a sentence citing a handle that does not exist;
- a sentence without any handle (the checks cannot know what it rests on);
- a sentence a verifier problem points at (it quotes or paraphrases that sentence);
- a sentence holding a number the code checks found in no cited query result;
- a sentence naming (in backticks) an object the index, the question and the evidence all lack.
What remains is shown with a note saying how many statements were removed. If nothing cited remains,
the answer is withheld as before.
"""

from __future__ import annotations

import re

from eai.answer.citations import GROUP, handles_in

_FENCE = re.compile(r"(?ms)^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?^[ \t]*\1[ \t]*$")
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9`*\[(])|(?<=-->)\s+(?=[A-Z0-9`*\[(])")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{3,}")
_QUOTED = re.compile(r"['\"‘“`]([^'\"’”`]{12,200})['\"’”`]")
_STOP = {"that", "this", "with", "from", "which", "their", "there", "these", "those", "does", "have", "into",
         "only", "also", "when", "where", "what", "were", "been", "being", "they", "them", "than", "then",
         "claim", "claims", "evidence", "supported", "support", "supports", "cited", "cite", "draft", "states",
         "state", "shows", "show", "mention", "mentions", "answer", "provided", "however", "because", "about"}
_SOURCES = re.compile(r"(?im)^\s*\**sources?\**\s*:.*$")
NOTE = ("_{n} statement{s} removed: the checks could not confirm {them} from the cited evidence._")


def _words(text: str) -> set[str]:
    return {w.lower().strip(".") for w in _WORD.findall(GROUP.sub(" ", text)) if w.lower() not in _STOP}


def _flagged(sentence: str, problems: list[str]) -> bool:
    low = sentence.lower()
    words = _words(sentence)
    for p in problems:
        if any(q.lower().strip() in low for q in _QUOTED.findall(p)):
            return True
        pw = _words(p)
        if words and len(words & pw) / len(words) >= 0.6 and len(words & pw) >= 3:
            return True
    return False


def _bad_numbers(problems: list[str]) -> list[float]:
    """The numbers a code check found in no cited query result (written with :g, so 1.03417e+06 is possible)."""
    out = []
    for p in problems:
        m = re.search(r"not in the cited query results: (.+?)\. Compute", p)
        for tok in (m.group(1).split(", ") if m else []):
            try:
                out.append(float(tok))
            except ValueError:
                pass
    return out


def _has_number(sentence: str, values: list[float]) -> bool:
    from eai.data_answers import numbers_in

    found = numbers_in(sentence)
    return any(abs(x - v) <= 1e-5 * max(1.0, abs(v)) for v in values for x in found)


def _norm_sentence(text: str) -> str:
    """A sentence as the fact-check model read it: no handles, markdown, list marks or hidden quotes."""
    from eai.answer.factcheck import sentence_text

    return sentence_text(text)[:300].casefold()


def _mark_link(sentence: str) -> str:
    """The sentence with a note, before its citations and final stop, that the knowledge graph does not confirm
    its link."""
    m = re.search(r"\s*(?:\[S\d+(?:\s*[,;]\s*S\d+)*\]\s*|<!--.*?-->\s*)*[.!?]?\s*$", sentence, re.S)
    cut = m.start() if m else len(sentence)
    return sentence[:cut] + " (the knowledge graph does not confirm this link)" + sentence[cut:]


def keep_confirmed(draft: str, problems: list[str], known: set[str]) -> tuple[str | None, int]:
    """(the draft without unconfirmed statements, how many were removed); (None, n) when nothing cited is left."""
    from eai.answer import claims, factcheck
    from eai.answer.names import PROBLEM as NAMES
    from eai.answer.names import names_in_problems

    code = (NAMES, claims.QUOTE_PROBLEM, claims.NUMBER_PROBLEM, claims.LINK_PROBLEM, claims.UNSTABLE_PROBLEM,
            factcheck.PROBLEM)
    model_problems = [p for p in problems if not p.startswith(("Only ", "These handles do not exist",
                                                                "The answer cites no evidence", *code))]
    numbers = _bad_numbers(problems) + claims.numbers_in_problems(problems)
    names = [f"`{n}" for n in names_in_problems(problems)]  # `name`, `name()` and `name(args)` all start like this
    quotes = [q for _, q in claims.quotes_in_problems(problems)]
    contradicted = {_norm_sentence(x) for x in factcheck.sentences_in_problems(problems)}
    links = claims.links_in_problems(problems)
    blocks, last = [], 0
    for m in _FENCE.finditer(draft):  # code blocks stay whole, kept or dropped with their attribution
        blocks.append(("text", draft[last:m.start()]))
        blocks.append(("code", m.group(0)))
        last = m.end()
    blocks.append(("text", draft[last:]))
    out, removed, kept_cited = [], 0, 0
    for kind, text in blocks:
        if kind == "code":
            if out and handles_in(out[-1]):
                out.append(text)
            continue
        text = _SOURCES.sub("", text)
        lines = []
        for line in text.split("\n"):
            if not line.strip() or line.lstrip().startswith(("#", "|")):
                lines.append(line)  # headings and tables: kept, tables are judged by their own cells' handles
                continue
            prefix = re.match(r"\s*(?:[-*+]|\d+[.)])\s+", line)
            lead = prefix.group(0) if prefix else ""
            kept = []
            for s in _SENT.split(line[len(lead):]):
                if not s.strip():
                    continue
                cites = handles_in(s)
                plain = len(re.sub(r"\W", "", s)) < 20  # a short label or connective
                bad = (any(h not in known for h in cites)
                       or (not cites and not plain)
                       or _flagged(s, model_problems)
                       or (bool(numbers) and _has_number(GROUP.sub(" ", s), numbers))
                       or any(n + c in s for n in names for c in "`([")
                       or any(f'"{q}"' in s or f"“{q}”" in s for q in quotes)
                       or (bool(contradicted) and _norm_sentence(s) in contradicted))
                if not bad and any(f"`{a}`" in s and f"`{b}`" in s for a, b in links):
                    s = _mark_link(s)  # kept, but the reader is told the graph does not confirm the link
                if bad:
                    removed += 1 if not plain else 0
                else:
                    kept.append(s)
                    kept_cited += bool(cites)
            if kept:
                lines.append(lead + " ".join(kept))
        out.append("\n".join(lines))
    body = re.sub(r"\n{3,}", "\n\n", claims.strip_quotes("".join(out))).strip()
    body = re.sub(r"(?m)^(#{1,6} .*)\n+(?=#{1,6} |\Z)", "", body).strip()  # headings left with nothing under them
    if not kept_cited:
        return None, removed
    used = handles_in(body)
    if removed:
        body += "\n\n" + NOTE.format(n=removed, s="" if removed == 1 else "s", them="it" if removed == 1 else "them")
    return body + "\n\nSources: " + "".join(f"[{h}]" for h in used), removed
