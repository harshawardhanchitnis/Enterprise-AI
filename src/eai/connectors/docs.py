"""Markdown docs connector: one passage per heading section, with exact line ranges."""

from __future__ import annotations

import re

from eai.connectors.base import FileContext, node_id, passage_id, slugify
from eai.models import ConnectorResult, Edge, Node, Passage

_HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")
_BADGE = re.compile(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)|!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
MAX_SECTION_LINES = 80
PART_LINES = 60


def clean_title(title: str) -> str:
    """Drop badge images and keep link text, so headings read as plain words."""
    title = _BADGE.sub("", title)
    title = _LINK.sub(r"\1", title)
    return re.sub(r"\s+", " ", title).strip() or "Untitled"


class DocsConnector:
    name = "docs"
    extensions = (".md", ".markdown")
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        lines = ctx.text.splitlines()
        result = ConnectorResult()
        if not lines:
            return result

        sections: list[tuple[str, int, int]] = []  # (breadcrumb, start, end)
        stack: list[tuple[int, str]] = []
        current_title, current_start = "Introduction", 1
        in_fence = False
        for idx, line in enumerate(lines, start=1):
            if line.lstrip().startswith("```"):
                in_fence = not in_fence
                continue
            m = None if in_fence else _HEADING.match(line)
            if not m:
                continue
            if idx > current_start or current_title != "Introduction":
                sections.append((current_title, current_start, idx - 1))
            level, title = len(m.group(1)), clean_title(m.group(2))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            current_title = " > ".join(t for _, t in stack)
            current_start = idx
        sections.append((current_title, current_start, len(lines)))

        file_node = node_id("doc", "file", f"{ctx.source}/{ctx.path}")
        result.nodes.append(Node(id=file_node, kind="doc", layer="doc", name=ctx.path, source=ctx.source,
                                 path=ctx.path))
        for title, start, end in sections:
            body = lines[start - 1:end]
            if not any(s.strip() for s in body):
                continue
            parts = [(start, end)] if end - start + 1 <= MAX_SECTION_LINES else [
                (s, min(s + PART_LINES - 1, end)) for s in range(start, end + 1, PART_LINES)]
            for p_start, p_end in parts:
                pid = passage_id(ctx.source, ctx.commit, ctx.path, p_start, p_end)
                sid = node_id("doc", "section", f"{ctx.source}/{ctx.path}#{slugify(title)}")
                text = f"DOC {ctx.path}: {title}\n\n" + "\n".join(lines[p_start - 1:p_end])
                result.passages.append(Passage(
                    id=pid, source=ctx.source, path=ctx.path, layer="doc", language="markdown", kind="section",
                    symbol=title, start_line=p_start, end_line=p_end, commit=ctx.commit,
                    commit_date=ctx.commit_date, text=text, node_id=sid,
                ))
                if p_start == start:
                    result.nodes.append(Node(id=sid, kind="section", layer="doc", name=title, source=ctx.source,
                                             path=ctx.path, passage_id=pid))
                    result.edges.append(Edge(src=file_node, dst=sid, type="contains", evidence=pid))
        return result
