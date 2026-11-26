"""Code checks on the claims of a written answer (fewer made-up claims, steps 2, 3, 4 and 8).

Each check turns a "trust the model reviewer" question into something code can decide:

- **quotes** (step 2): the writer adds, after a cited sentence, the exact words of the excerpt that show it, as a
  hidden HTML comment ``<!-- S2: "exact words" -->``. Code checks the words occur in that excerpt. A quote that is
  not there marks its sentence unsupported. Sentences without a quote are not penalised: the check only ever acts
  on what the model claimed it copied. The comments are removed before anyone sees the answer.
- **numbers** (step 3): every number in the answer (outside code, list numbering and small counts) must appear in
  the question or in an excerpt or query result that was shown.
- **links** (step 4): "`X` reads / loads / feeds / calls / maps to `Y`" where both names resolve to graph objects:
  the graph must have a short path between them (or a load statement that reads one to fill the other).
- **consistency** (step 8): two samples of the same answer; names and numbers in the first that the second does not
  repeat are unstable claims.
"""

from __future__ import annotations

import difflib
import re

from eai.answer.citations import GROUP

QUOTE = re.compile(r"<!--\s*(S\d+)\s*:\s*[\"“](.+?)[\"”]\s*-->", re.S)
_ANY_COMMENT = re.compile(r"[ \t]*<!--.*?-->", re.S)
_OPEN_COMMENT = re.compile(r"[ \t]*<!--(?:(?!-->).)*\Z", re.S)  # a comment cut off by the output limit
_FENCE = re.compile(r"(?ms)^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?^[ \t]*\1[ \t]*$")
# a hidden quote stays with the sentence before it, whether it was put before or after the full stop
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9`*\[(])|(?<=-->)\s+(?=[A-Z0-9`*\[(])|\n+")
QUOTE_PROBLEM = "These quoted words are not in the excerpt they cite"
NUMBER_PROBLEM = "These numbers are in no question, excerpt or query result shown"
LINK_PROBLEM = "These links are not confirmed by the knowledge graph"
UNSTABLE_PROBLEM = "A second answer to the same question did not repeat these claims"
MIN_QUOTE_WORDS = 3
QUOTE_MATCH = 0.85  # share of the quote's words that must occur in order in the excerpt (copying slips allowed)


def _plain(text: str) -> str:
    # quotes, markdown and escape characters are copying slips, not changes of meaning (\\d{10} for \d{10})
    text = re.sub(r"\\[nrt]", " ", text or "")  # a multi-line copy written with escaped line breaks
    return re.sub(r"\s+", " ", re.sub(r"[`*_\"'“”‘’\\]", "", text)).strip().casefold()


def strip_quotes(text: str) -> str:
    """The answer as the reader sees it: hidden quote comments (and a cut-off one at the end) removed."""
    out = _OPEN_COMMENT.sub("", _ANY_COMMENT.sub("", text or ""))
    return re.sub(r"[ \t]+\n", "\n", out)


def _found(quote: str, excerpt: str) -> bool:
    q, e = _plain(quote), _plain(excerpt)
    if not q:
        return True
    if q in e:
        return True
    qw, ew = q.split(), e.split()
    if len(qw) < MIN_QUOTE_WORDS:
        return True  # too short to judge: "id" or "owners" proves nothing either way
    match = difflib.SequenceMatcher(None, qw, ew, autojunk=False)
    return sum(b.size for b in match.get_matching_blocks()) / len(qw) >= QUOTE_MATCH


def check_quotes(answer: str, excerpts: dict[str, str]) -> dict:
    """{"given": n quotes, "failed": [{"handle", "quote", "sentence"}]}; a quote naming an unknown handle fails."""
    failed, given, text = [], 0, answer or ""
    for m in QUOTE.finditer(text):  # over the whole answer: a quote may span lines
        given += 1
        handle, quote = m[1], m[2].strip()
        if handle not in excerpts or not _found(quote, excerpts[handle]):
            starts = [b.end() for b in _SENTENCE.finditer(text, 0, m.start())]
            sentence = text[starts[-1] if starts else 0:m.end()]
            failed.append({"handle": handle, "quote": quote[:160], "sentence": strip_quotes(sentence).strip()[:300]})
    return {"given": given, "failed": failed}


def quote_problem(failed: list[dict]) -> str:
    return (f"{QUOTE_PROBLEM}: " + "; ".join(f'[{f["handle"]}] "{f["quote"]}"' for f in failed[:6])
            + ". Quote the excerpt exactly, cite the excerpt that shows the claim, or remove the claim.")


def quotes_in_problems(problems: list[str]) -> list[tuple[str, str]]:
    """(handle, quote) pairs a ``quote_problem`` finding listed."""
    out = []
    for p in problems:
        if p.startswith(QUOTE_PROBLEM):
            out += re.findall(r'\[(S\d+)\] "(.+?)"(?=; \[S\d+\] "|\. Quote the excerpt)', p)
    return out


# ------------------------------------------------------------------ numbers
def untraced_numbers(answer: str, question: str, evidence: list[str]) -> list[float]:
    """Numbers in an answer that neither the question nor any excerpt or query result it was given contains.
    Code and diagram blocks, citation handles, hidden quotes, list numbering, numbers inside identifiers and small
    counts (up to 12) are ignored."""
    from eai.data_answers import _matches, numbers_in

    text = _FENCE.sub(" ", strip_quotes(answer))
    text = re.sub(r"`[^`\n]*`", " ", text)  # `v2`, `Fact_Sale`, `GET /v2/pets`: names, not quantities
    text = GROUP.sub(" ", text)
    text = re.sub(r"\[\s*Q\d+(?:\s*[,;]\s*Q\d+)*\s*\]", " ", text)
    text = re.sub(r"(?m)^\s*(?:#+\s*)?(?:step\s+)?\d+[.):]\s", " ", text, flags=re.I)
    known = numbers_in(question) + [n for t in evidence for n in numbers_in(t)]
    out: list[float] = []
    for n in numbers_in(text):
        if abs(n) > 12 and not any(_matches(n, v) for v in known) and n not in out:
            out.append(n)
    return out


def number_problem(numbers: list[float]) -> str:
    return (f"{NUMBER_PROBLEM}: " + ", ".join(f"{n:g}" for n in numbers[:10])
            + ". Use only numbers the evidence shows, or remove them.")


def numbers_in_problems(problems: list[str]) -> list[float]:
    out = []
    for p in problems:
        if p.startswith(NUMBER_PROBLEM):
            for tok in p.split(": ", 1)[1].split(". Use only", 1)[0].split(", "):
                try:
                    out.append(float(tok))
                except ValueError:
                    pass
    return out


# ------------------------------------------------------------------ links between objects
_NAME = r"`([^`\n]{2,120})`"
_VERB = (r"(?:reads?(?: from)?|is read by|are read by|read by|loads?(?: into| from)?|is loaded (?:into|from|by)|"
         r"feeds?(?: into)?|is fed by|fills?|populates?|is populated by|calls?|is called by|maps? (?:to|onto)|"
         r"is mapped to|writes?(?: to| into)?|is written by|inserts? into|selects? from|queries|joins?(?: to| with)?|"
         r"references?|is referenced by|depends? on|derives? from|is derived from|is built from|builds|uses|"
         r"is used by|sources? from|pulls? from|aggregates?)")
_LINK = re.compile(_NAME + r"[^`.;:\n]{0,40}?\b" + _VERB + r"\b[^`.;:\n]{0,30}?" + _NAME, re.I)
_HEDGED = re.compile(r"\b(?:possible|possibly|may|might|could|likely|probably|not confirmed|unconfirmed|appears? to)\b",
                     re.I)


def link_claims(answer: str) -> list[tuple[str, str, str]]:
    """(name, relation, name) for every "`X` <relation> `Y`" in prose; hedged sentences are already honest."""
    prose = _FENCE.sub(" ", strip_quotes(answer))
    out = []
    for sentence in _SENTENCE.split(prose):
        if _HEDGED.search(sentence):
            continue
        for m in _LINK.finditer(sentence):
            out.append((m[1].strip(), re.sub(r"\s+", " ", m[0][len(m[1]) + 2:].split("`")[0]).strip(), m[2].strip()))
    return out


def unconfirmed_links(answer: str, graph, sources: set[str] | None, lineage: dict[str, set[str]] | None = None
                      ) -> list[str]:
    """"X -> Y" for each claimed link whose two ends are graph objects in scope with no short path between them and no
    load statement joining them. A name that does not resolve is left to the name check."""
    from eai.answer.diagram import _Index

    if graph is None:
        return []
    claims = link_claims(answer)
    if not claims:
        return []
    index, lineage = _Index(graph, sources), lineage or {}
    out: list[str] = []
    for a, _, b in claims:
        x = index.resolve(re.sub(r"\(.*\)$", "", a), "object")
        y = index.resolve(re.sub(r"\(.*\)$", "", b), "object")
        if x is None or y is None or x == y or index.near(x, y):
            continue
        sa, sb = (".".join(n.split(".")[-2:]).lower() for n in (a, b))
        if sa in lineage.get(sb, set()) or sb in lineage.get(sa, set()):
            continue
        pair = f"{a} -> {b}"
        if pair not in out:
            out.append(pair)
    return out


def link_problem(links: list[str]) -> str:
    return (f"{LINK_PROBLEM}: " + "; ".join(f"`{x}`" for x in links[:6])
            + ". Cite the definition that shows each link, or call it possible.")


def links_in_problems(problems: list[str]) -> list[tuple[str, str]]:
    out = []
    for p in problems:
        if p.startswith(LINK_PROBLEM):
            for pair in re.findall(r"`([^`]+ -> [^`]+)`", p):
                a, b = pair.split(" -> ", 1)
                out.append((a, b))
    return out


# ------------------------------------------------------------------ two samples
def claim_set(answer: str) -> tuple[set[str], set[float]]:
    """The names (backticked) and quantities (above 12) an answer states."""
    from eai.answer.names import candidates, norm
    from eai.data_answers import numbers_in

    text = strip_quotes(answer)
    names = {norm(n) for n, _ in candidates(text)}
    plain = GROUP.sub(" ", re.sub(r"`[^`\n]*`", " ", _FENCE.sub(" ", text)))
    return names, {n for n in numbers_in(plain) if abs(n) > 12}


def unstable_claims(first: str, second: str) -> list[str]:
    """Names and numbers the first answer states that the second leaves out or states differently."""
    from eai.data_answers import _matches

    names_a, nums_a = claim_set(first)
    names_b, nums_b = claim_set(second)
    out = sorted(f"`{n}`" for n in names_a - names_b)
    out += [f"{n:g}" for n in sorted(nums_a) if not any(_matches(n, m) or _matches(m, n) for m in nums_b)]
    return out


def unstable_problem(claims: list[str]) -> str:
    return (f"{UNSTABLE_PROBLEM}: " + ", ".join(claims[:10])
            + ". Claims a model does not repeat are more often made up; check them against the cited excerpts.")
