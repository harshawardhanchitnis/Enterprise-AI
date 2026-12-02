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


# Asking for particular rows rather than how something works: which/who, a list, an extreme or a condition.
_LOOKUP = re.compile(
    r"\b(?:which|who|whose|list|name the|show me|most recent|latest|earliest|oldest|newest|largest|smallest|"
    r"biggest|most|fewest|least|exactly|more than|fewer than|less than|at least|at most|below|above|not yet|"
    r"never|without)\b", re.I)
# ...unless it asks how the estate works: its code, loads, reports or tools, or why and how something happens.
_ABOUT_PROCESS = re.compile(
    r"\b(?:how (?:does|do|is|are|can|would|should)|why|explain|describe|what happens|exceptions?|classes|"
    r"methods?|functions?|api|requests?|responses?|endpoints?|templates?|forms?|controllers?|repositor(?:y|ies)|"
    r"etl|ssis|dax|dbt|kpis?|slicers?|dashboards?|pages?|visuals?|loads?|loaded|loading|pipelines?|"
    r"materiali[sz]\w*|parameters?|configur\w*|profiles?|scripts?|rename\w*|renaming|break|breaks|depends?|"
    r"code|commit|lineage)\b", re.I)
# Table words too general to say a question is about rows ("date", "type", "status").
_GENERIC_WORDS = {"date", "dates", "type", "types", "status", "line", "lines", "event", "events", "note", "notes",
                  "check", "checks", "item", "items", "code", "system", "parameters", "people", "model", "colors",
                  "month", "region_month", "bi", "dw", "src", "dim", "fact", "v", "stg", "staging", "landing"}


def _words_of(name: str) -> list[str]:
    """The words of a table name: BuyingGroups -> buying groups, dw_fact_invoice -> invoice."""
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).replace("_", " ").lower().split()
    return [w for w in spaced if w not in {"bi", "dw", "src", "dim", "fact", "v", "stg", "vw"}]


def _row_words(table_names: list[str]) -> set[str]:
    """Phrases that name the rows of a sample database's tables, singular and plural, generic words left out."""
    out: set[str] = set()
    for name in table_names:
        words = _words_of(name)
        if not words:
            continue
        for phrase in {" ".join(words), words[-1]}:
            if phrase in _GENERIC_WORDS or len(phrase) < 4:
                continue
            stem = re.sub(r"(?:ies)$", "y", phrase) if phrase.endswith("ies") else re.sub(r"s$", "", phrase)
            out |= {phrase, stem}  # "pets" -> "pet": a short singular still names the rows of a longer table name
    return {p for p in out if p and p not in _GENERIC_WORDS and len(p) >= 3}


def _mentions_rows(question: str, phrases: set[str]) -> bool:
    low = " " + re.sub(r"[^a-z0-9]+", " ", question.lower()) + " "
    return any(re.search(rf" {re.escape(p)}(?:s|es)? ", low) for p in phrases)


def looks_like_row_lookup(question: str, table_names: list[str]) -> bool:
    """A question that asks for particular rows of a sample database's tables (which pets, who owns, the most recent
    visit), not how the estate works: the verified data service should answer it from the data."""
    if _ABOUT_OBJECTS.search(question) or _ABOUT_PROCESS.search(question) or is_definition(question):
        return False
    return bool(_LOOKUP.search(question)) and _mentions_rows(question, _row_words(table_names))


def wants_data(runtime, question: str, systems: list[str] | None) -> bool:
    """Whether Chat should ask the verified data service first: a calculation, or a lookup of rows that a built
    sample database of the question's systems (every built one when none is chosen) holds. The service still
    decides: when it cannot answer from the data, Chat answers from the sources as before."""
    if is_calculation(question):
        return True
    boxes = runtime.settings.sandboxes(built_only=True)
    names: list[str] = []
    for system, box in boxes.items():
        if systems and system not in systems:
            continue
        names += _table_names(box.database)
    return bool(names) and looks_like_row_lookup(question, names)


_TABLES: dict[str, list[str]] = {}


def _table_names(database) -> list[str]:
    key = str(database)
    if key not in _TABLES:
        import sqlite3

        try:
            con = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
            try:
                _TABLES[key] = [r[0] for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%'")]
            finally:
                con.close()
        except sqlite3.Error:
            _TABLES[key] = []
    return _TABLES[key]
