"""Curated onboarding guides: a source named ``<system>-guide`` holds a system's conventions, traps and definitions.

Discovery puts guide sections first for convention questions (``eai.retrieval.discovery``). The data service
also gives the SQL writer the sections that change a query ("Traps", "Money"), so a count of orders is not a
count of lines there either.
"""

from __future__ import annotations

import re
from pathlib import Path

from eai.config import Settings

GUIDE_SUFFIX = "-guide"
SQL_SECTIONS = re.compile(r"\b(?:traps?|money|units?|conventions?)\b", re.I)
MAX_CHARS = 3200


def guide_files(settings: Settings, system: str) -> list[Path]:
    files: list[Path] = []
    for source in settings.sources:
        if source.name.endswith(GUIDE_SUFFIX) and (source.system or source.name) == system and source.path.is_dir():
            for pattern in source.include:
                files += sorted(p for p in source.path.glob(pattern) if p.is_file() and p.suffix.lower() == ".md")
    return list(dict.fromkeys(files))


def sections(text: str) -> list[tuple[str, str]]:
    """(heading, body) for each ``##`` section of a Markdown guide."""
    parts = re.split(r"(?m)^##\s+(.+?)\s*$", text)
    return [(parts[i].strip(), parts[i + 1].strip()) for i in range(1, len(parts) - 1, 2)]


def sql_notes(settings: Settings, system: str, max_chars: int = MAX_CHARS) -> str:
    """The guide sections a query writer needs, cut to max_chars; '' when the system has no guide."""
    out: list[str] = []
    for path in guide_files(settings, system):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        out += [f"{heading}:\n{body}" for heading, body in sections(text) if SQL_SECTIONS.search(heading)]
    notes = "\n\n".join(out)
    return notes if len(notes) <= max_chars else notes[:max_chars].rsplit("\n", 1)[0] + "\n…"
