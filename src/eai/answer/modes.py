"""How long an answer should be, and whether a question is a calculation for the sample databases.

``quick``: a direct answer and its key facts, for lookups such as a table's grain or a column's meaning.
``explain``: the full, sectioned answer (with a diagram for flows), for broad, how-to and why questions.
``auto`` picks between them from the question and the evidence plan; the person can always ask for the other.
"""

from __future__ import annotations

import re

MODES = ("auto", "quick", "explain")

_EXPLAIN = re.compile(
    r"\b(?:explain|why|how (?:does|do|is|are|can|to|should|would)|steps?|walk ?(?:me )?through|walkthrough|compare|"
    r"comparison|overview|describe|architecture|diagram|draw|flow|lineage|pipeline|end[- ]to[- ]end|main|key|"
    r"important|core|list|all|every|summar(?:y|i[sz]e)|in (?:detail|depth)|prepare|design|impact)\b", re.I)

# Counting, totals and extremes over rows: a job for the verified data service, not for retrieved prose.
_CALCULATION = re.compile(
    r"\b(?:how many|how much|count of|number of|totals?|sum of|average|avg|mean|median|highest|lowest|"
    r"maximum|minimum|top \d+|percentage|share of|ratio)\b", re.I)
# ...unless the question counts or ranks the estate's own objects ("how many tables", "top 5 reports").
_ABOUT_OBJECTS = re.compile(
    r"\b(?:tables?|views?|columns?|fields?|measures?|reports?|pages?|visuals?|packages?|jobs?|procedures?|"
    r"files?|scripts?|classes|methods?|endpoints?|layers?|models?|relationships?|foreign keys?|schemas?|"
    r"indexes|passages?|sources?)\b", re.I)


def resolve(requested: str | None, question: str, discovery: dict | None = None) -> str:
    if requested in ("quick", "explain"):
        return requested
    discovery = discovery or {}
    if discovery.get("intent") in ("inventory", "overview") or discovery.get("requested_count"):
        return "explain"
    if _EXPLAIN.search(question) or len(question.split()) > 28:
        return "explain"
    return "quick"


# ...or asks how something is defined: what a view includes or counts, a measure's parts, a table's grain.
_DEFINITION = re.compile(
    r"\b(?:which (?:\w+ ){0,3}(?:is|are) (?:included|excluded|counted)|is (?:it|this|that|the \w+) (?:a )?count(?:ed)? "
    r"(?:of|by)|count of (?:rows|lines)|or distinct|numerator|denominator|grain|defined|definition|"
    r"what does \S+(?: \S+){0,6} (?:count|mean|include|measure))\b", re.I)


def is_definition(question: str) -> bool:
    return bool(_DEFINITION.search(question))


def is_calculation(question: str) -> bool:
    return (bool(_CALCULATION.search(question)) and not _ABOUT_OBJECTS.search(question)
            and not is_definition(question))
