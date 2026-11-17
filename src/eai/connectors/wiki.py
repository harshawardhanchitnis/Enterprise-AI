"""Line-cited Markdown documentation with scoped, confidence-labelled asset mentions."""

from __future__ import annotations

import re
from collections import defaultdict

from eai.connectors.docs import DocsConnector
from eai.models import Edge

_QUALIFIED = re.compile(r"(?<![\w.\[\]/-])(?:[A-Za-z_]\w*|\[[\w ]+\])(?:\.(?:[A-Za-z_]\w*|\[[\w ]+\])){1,4}(?![\w/-])")
_INLINE = re.compile(r"`([\w][\w ]{1,80})`|(?<!\*)\*([\w][\w ]{1,80})\*(?!\*)")
_CELL = re.compile(r"^\|\s*([\w][\w ]{1,80}?)\s*\|")
_ASSETS = {"table", "view", "column", "procedure", "function", "package", "job", "report"}
WWI_ASSET_SOURCES = ("wwi-oltp", "wwi-dw", "wwi-etl", "wwi-bi")


class WikiConnector(DocsConnector):
    name = "wiki"

    def __init__(self, asset_sources: tuple[str, ...]):
        self.asset_sources = asset_sources

    def parse(self, ctx):
        result = super().parse(ctx)
        for passage in result.passages:
            matches = set()
            for line, body in enumerate(ctx.text.splitlines()[passage.start_line - 1:passage.end_line],
                                        passage.start_line):
                # Wiki URLs and link targets do not name graph assets.
                body = re.sub(r"\]\([^)]+\)|https?://\S+", "]", body)
                matches.update((m.group(), line, True) for m in _QUALIFIED.finditer(body))
                matches.update((next(g for g in m.groups() if g is not None), line, False) for m in _INLINE.finditer(body))
                if cell := _CELL.match(body):
                    matches.add((cell.group(1), line, False))
            heading = passage.symbol.casefold()
            if heading.endswith("schemas"):
                # The first column in these catalog sections describes schemas, not tables.
                matches = {match for match in matches if match[2]}
            hint = "dimension" if heading.endswith("dimension tables") else "fact" if heading.endswith("fact tables") else ""
            result.facts.append({"type": "wiki_mentions", "section": passage.node_id, "passage": passage.id,
                                 "asset_sources": self.asset_sources, "matches": sorted(matches, key=lambda m: (m[1], m[0])),
                                 "schema_hint": hint})
        return result


def _key(name: str) -> str:
    return name.replace("[", "").replace("]", "").casefold()


def link_wiki(facts, nodes, keep) -> None:
    records = [f for f in facts if f.get("type") == "wiki_mentions"]
    indexes = {}
    for allowed in {tuple(f["asset_sources"]) for f in records}:
        full = defaultdict(set)
        qualified_names = defaultdict(set)
        suffix = defaultdict(set)
        for n in nodes.values():
            if n.source not in allowed or n.kind not in _ASSETS:
                continue
            if n.layer == "bi" and n.kind != "report":
                continue
            name = _key(n.name)
            full[name].add(n.id)
            parts = name.split(".")
            if len(parts) > 1:
                if n.layer == "data" and len(parts) == (4 if n.kind == "column" else 3):
                    # The SQL connector prefixes the database. A complete schema.object
                    # (or schema.object.column) is still exact when unique in the linked estate.
                    qualified_names[".".join(parts[1:])].add(n.id)
                if n.kind != "column":  # unqualified column names would produce broad, misleading matches
                    suffix[parts[-1]].add(n.id)
        indexes[allowed] = full, qualified_names, suffix

    best = {}
    for f in records:
        full, qualified_names, suffix = indexes[tuple(f["asset_sources"])]
        section = f["section"]
        if section not in nodes:
            continue
        for raw, line, qualified in f["matches"]:
            name = _key(raw)
            candidates = full.get(name, set()) | qualified_names.get(name, set())
            confidence = "verified"
            if not candidates:
                confidence = "possible"
                hinted = f["schema_hint"] + "." + name
                candidates = ((qualified_names.get(hinted) if f["schema_hint"] else None)
                              or suffix.get(name, set())) if not qualified else set()
            if len(candidates) != 1:
                continue
            target = next(iter(candidates))
            key = section, target
            old = best.get(key)
            if old is None or (old.confidence == "possible" and confidence == "verified"):
                best[key] = Edge(src=section, dst=target, type="mentions", evidence=f["passage"], confidence=confidence,
                                 props={"mention": raw, "line": line, "documentation": True})
    for edge in best.values():
        keep(edge, edge.dst)
