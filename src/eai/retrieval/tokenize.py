"""Identifier-aware tokenisation, so BM25 matches `findByLastName` when someone types "last name"."""

from __future__ import annotations

import re

_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")

STOPWORDS = frozenset("""
a an and are as at be by for from has have how i in is it its of on or that the this to was were what when
where which who why will with does do did can could should would into than then there these those
public private protected static final void return new class import package this super null true false
""".split())


def split_identifier(word: str) -> list[str]:
    parts: list[str] = []
    for seg in word.split("_"):
        parts.extend(p for p in _CAMEL.split(seg) if p)
    return [p.lower() for p in parts]


def stem(token: str) -> str:
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def tokenize(text: str) -> list[str]:
    out: list[str] = []
    for w in _WORD.findall(text):
        parts = split_identifier(w)
        if len(parts) > 1:
            out.append(w.lower())  # keep the whole identifier as well
        out.extend(parts)
    return [stem(t) for t in out if len(t) > 1 and t not in STOPWORDS]
