"""Guesses which system a question is about, so look-alike objects in other systems stay out of the way.

A *marker* is a word that names things in one system only: "pet" and "vet" in PetClinic, "warehouse"
and "staging" in WideWorldImporters. Markers are learned from the index, not written by hand: a word is
a marker of a system when it appears in at least ``MIN_PASSAGES`` of that system's passages and at least
``PURITY`` of its use (as a share of each system's passages, so a big system does not win by size) is in
that one system.

Only names are read: the passage symbol and its header lines, without descriptions or file paths.
Code bodies are full of keywords that mean nothing about the domain (every T-SQL procedure says
``WITH EXECUTE AS OWNER``, which would make "owner" look like a warehouse word), and prose and folder
names would turn everyday words into markers of whichever system happens to have more of them.

The router scopes a question only when its markers all point to one system, and names those words.
With no markers, or markers of two systems, it abstains and every system is searched: a wrong guess
hides the right answer, while abstaining only lets some look-alikes in. In a conversation, a question
with no markers of its own keeps the system of the question before it. Code decides; no model is asked.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from eai.models import Passage
from eai.retrieval.tokenize import tokenize

MIN_PASSAGES = 3
PURITY = 0.9


@dataclass
class Route:
    system: str | None  # None: search every system
    markers: dict[str, list[str]] = field(default_factory=dict)  # system -> question words that point to it
    carried_from: str | None = None  # the earlier question the system was carried over from
    carried_markers: list[str] = field(default_factory=list)  # that question's words

    @property
    def reason(self) -> str:
        if self.system and self.carried_from is not None:
            return (f"no words of its own; kept {self.system} from an earlier question "
                    f"({', '.join(self.carried_markers)})")
        if self.system:
            return f"words found only in {self.system}: {', '.join(self.markers[self.system])}"
        if len(self.markers) > 1:
            return "words from several systems: " + "; ".join(f"{s}: {', '.join(w)}" for s, w in self.markers.items())
        return "no words that belong to one system"


# Header lines that are not the names of objects:
#  * prose and paths: descriptions are English, and folder names such as WWI's "Stored Procedures" would
#    make everyday words ("stored", "holds", "row") look like warehouse words;
#  * parts and steps: column lists and foreign keys (a big schema's columns, WebsiteURL or EmailAddress,
#    would claim "url" and "email"), and the numbered steps of an ETL container, which quote expressions
#    such as @[User::TableName] (each step also has its own passage, named after it).
_NOT_NAMES = ("Description:", "Column descriptions:", "- ", "File:", "Columns:", "Foreign keys:")
_STEP = re.compile(r"^\s*\d+\.\s")


def _names(p: Passage) -> str:
    head = p.text.split("\n\n", 1)[0]
    lines = [line for line in head.splitlines()
             if not line.lstrip().startswith(_NOT_NAMES) and not _STEP.match(line)]
    return " ".join([p.symbol, *lines])


class SystemRouter:
    def __init__(self, passages: list[Passage], system_of_source: dict[str, str]):
        sizes: Counter[str] = Counter()
        counts: dict[str, Counter[str]] = defaultdict(Counter)  # word -> system -> passages
        for p in passages:
            system = system_of_source.get(p.source)
            if system is None:
                continue
            sizes[system] += 1
            for word in set(tokenize(_names(p))):
                counts[word][system] += 1
        self.systems = sorted(sizes)
        self.markers: dict[str, str] = {}
        for word, by_system in counts.items():
            rates = {s: n / sizes[s] for s, n in by_system.items()}
            best = max(rates, key=rates.get)
            if by_system[best] >= MIN_PASSAGES and rates[best] / sum(rates.values()) >= PURITY:
                self.markers[word] = best

    def route(self, question: str) -> Route:
        found: dict[str, list[str]] = {}
        for word in dict.fromkeys(tokenize(question)):
            system = self.markers.get(word)
            if system:
                found.setdefault(system, []).append(word)
        system = next(iter(found)) if len(found) == 1 and len(self.systems) > 1 else None
        return Route(system=system, markers=found)

    def route_conversation(self, question: str, earlier: list[str], look_back: int = 3) -> Route:
        """Route a question in a conversation (earlier: the user's previous questions, oldest first).

        A question with no marker words of its own keeps the system of the latest earlier question
        that had one: "Which fields does a person have?" after a question about pet owners stays in
        PetClinic. A question with its own markers is never overridden, and an earlier question with
        markers of two systems ends the look-back, since the conversation was not about one system.
        """
        route = self.route(question)
        if route.system or route.markers:
            return route
        for previous in reversed(earlier[-look_back:]):
            prev = self.route(previous)
            if prev.system:
                return Route(system=prev.system, markers={}, carried_from=previous,
                             carried_markers=prev.markers[prev.system])
            if prev.markers:
                break
        return route
