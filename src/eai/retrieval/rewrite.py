"""Query rewriting (the capstone's query-side technique): expands plain-English questions with the
code and data identifiers they describe, so "owner repository" also searches `OwnerRepository`.
Deterministic and measurable: Recall@5 is reported with and without it."""

from __future__ import annotations

from dataclasses import dataclass, field

from eai.models import Passage
from eai.retrieval.tokenize import STOPWORDS, split_identifier, stem, tokenize

WEAK_PARTS = frozenset({"get", "set", "is", "by", "with", "for", "to", "of", "the", "and", "or", "id", "init",
                        "process", "do", "on"})
MAX_ADDED = 8


@dataclass
class Rewritten:
    original: str
    expanded: str
    added: list[str] = field(default_factory=list)


class QueryRewriter:
    def __init__(self, passages: list[Passage]):
        self.idents: dict[str, frozenset[str]] = {}
        self.where: dict[str, set[str]] = {}  # identifier -> sources it appears in
        for p in passages:
            for ident in _identifiers(p):
                parts = frozenset(stem(x) for x in split_identifier(ident)
                                  if x not in WEAK_PARTS and x not in STOPWORDS and len(x) > 1)
                if len(parts) >= 2:
                    self.idents[ident] = parts
                    self.where.setdefault(ident, set()).add(p.source)

    def rewrite(self, query: str, sources: set[str] | None = None) -> Rewritten:
        """Add identifiers whose parts all appear in the query; with sources, only identifiers found there."""
        q = set(tokenize(query))
        matches = [(len(parts), ident) for ident, parts in self.idents.items()
                   if parts <= q and (sources is None or self.where[ident] & sources)]
        matches.sort(key=lambda m: (-m[0], m[1]))
        added = [ident for _, ident in matches[:MAX_ADDED] if ident.lower() not in query.lower()]
        expanded = query if not added else f"{query} {' '.join(added)}"
        return Rewritten(original=query, expanded=expanded, added=added)


def _identifiers(p: Passage) -> set[str]:
    out: set[str] = set()
    for seg in p.symbol.replace("/", ".").split("."):
        seg = seg.strip()
        if seg and seg.replace("_", "").isalnum():
            out.add(seg)
    return out
