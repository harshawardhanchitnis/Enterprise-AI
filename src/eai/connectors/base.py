"""The contract every connector implements, plus ID helpers shared by all connectors.

A connector turns one file into passages (citable evidence) and graph facts (nodes and edges).
Adding a new source type, such as Power BI models or SSIS packages, means adding one connector;
nothing downstream changes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from eai.models import ConnectorResult


@dataclass
class FileContext:
    source: str
    path: str  # repo-relative, forward slashes
    text: str
    commit: str | None = None
    commit_date: str | None = None
    sql_dialect: str = "postgres"
    database: str | None = None  # SQL Server database the source belongs to, if configured
    root: Path | None = None  # source root, for connectors that read sibling files (Power BI reports)
    abs_path: Path | None = None  # set for binary connectors (.pbix), which get no text


class Connector(Protocol):
    name: str
    extensions: tuple[str, ...]
    binary: bool

    def parse(self, ctx: FileContext) -> ConnectorResult: ...


def node_id(layer: str, kind: str, qualified: str) -> str:
    return f"{layer}:{kind}:{qualified}"


def passage_id(source: str, commit: str | None, path: str, start: int, end: int) -> str:
    rev = (commit or "workdir")[:7]
    return f"{source}@{rev}:{path}#L{start}-L{end}"


def anchor_passage_id(source: str, commit: str | None, path: str, anchor: str) -> str:
    """For content without line numbers (a binary .pbix, a report page assembled from many files)."""
    rev = (commit or "workdir")[:7]
    return f"{source}@{rev}:{path}#{anchor}"


def classpath_path(path: str) -> str | None:
    """A Java resource's classpath path (src/main/resources/db/data.sql -> db/data.sql), as Spring names it
    (classpath:db/data.sql, the view templates/owners/ownerDetails.html); None outside a resources folder."""
    marker = "src/main/resources/"
    i = path.find(marker)
    return path[i + len(marker):] if i >= 0 else None


def line_slice(text: str, start: int, end: int) -> str:
    """Return lines start..end (1-based, inclusive)."""
    lines = text.splitlines()
    return "\n".join(lines[start - 1 : end])


_SNAKE_1 = re.compile(r"(.)([A-Z][a-z]+)")
_SNAKE_2 = re.compile(r"([a-z0-9])([A-Z])")


def snake_case(name: str) -> str:
    """Spring Boot's default physical naming: firstName -> first_name."""
    s = _SNAKE_1.sub(r"\1_\2", name)
    return _SNAKE_2.sub(r"\1_\2", s).lower()


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "section"
