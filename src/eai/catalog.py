"""Table profiles and a data catalog for each system, generated at ingest from the graph and the sandboxes.

What one table is and how it is used is otherwise spread over many passages: the DDL, a dictionary entry,
the load statement, the views that read it and the Power BI model on top. A *table profile* puts it in one
citable passage: columns and keys, documented meaning and grain, row count and a few sample rows, what it is
loaded from, which tables point at it, and which views, measures and report pages use it.

The *data catalog* of a system lists every table and view by layer, and ranks the central tables with the
reasons for each rank (what they feed, what points at them, what they are built from). Broad questions
("the ten main tables", "explain this dataset") are then answerable from evidence instead of guesswork.

Everything here is derived from already indexed definitions and verified graph edges; nothing is inferred
from names alone. The ranking is a structural measure, and its text says so.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from eai.config import Settings
from eai.models import Edge, Node, Passage

TABLE_KINDS = {"table", "view", "materialized_view"}
PROFILE_KIND = "table_profile"
CATALOG_KIND = "data_catalog"
MAX_CHARS = 2300          # one passage fits the prompt's per-passage window (answer/prompt.py PASSAGE_CHARS)
CENTRAL = 12              # tables ranked in a catalog's "central tables" passage
SAMPLE_ROWS = 3
LAYER_NAMES = {"src": "Source", "stg": "Staging", "stage": "Staging", "raw": "Raw", "bronze": "Bronze",
               "silver": "Silver", "gold": "Gold", "dw": "Warehouse", "dim": "Warehouse", "fact": "Warehouse",
               "bi": "Reporting", "rpt": "Reporting", "mart": "Mart", "analytics": "Reporting"}


def short(name: str) -> str:
    """schema.table for a database-qualified name (CedarlineTempSample.dw.fact_sale_line -> dw.fact_sale_line)."""
    parts = name.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else name


def _code(name: str) -> str:
    return "`" + name.replace("`", "") + "`"


def _clip(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _names(items, n: int = 6) -> str:
    items = list(dict.fromkeys(items))
    shown = ", ".join(_code(i) for i in items[:n])
    return shown + (f" and {len(items) - n} more" if len(items) > n else "")


def _fields(text: str) -> dict[str, str]:
    """`Label: value` lines of a dictionary or definition passage."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = re.match(r"^([A-Z][A-Za-z ]{1,30}):\s*(.+)$", line.strip())
        if m and m[1] not in out:
            out[m[1]] = m[2].strip()
    return out


@dataclass
class Profile:
    node: Node
    system: str
    definition: Passage | None = None
    dictionary: dict[str, str] = field(default_factory=dict)
    dictionary_columns: list[str] = field(default_factory=list)
    columns: str = ""
    primary_key: list[str] = field(default_factory=list)
    fk_out: list[str] = field(default_factory=list)       # tables this one references
    fk_in: list[str] = field(default_factory=list)        # tables that reference this one
    loaded_by: list[str] = field(default_factory=list)    # scripts, packages and procedures that write it
    built_from: list[str] = field(default_factory=list)   # tables its load statement reads
    feeds: list[str] = field(default_factory=list)        # tables whose load statement reads this one
    views: list[str] = field(default_factory=list)
    metrics: list[str] = field(default_factory=list)
    bi_tables: list[str] = field(default_factory=list)
    measures: list[str] = field(default_factory=list)
    pages: list[str] = field(default_factory=list)
    reports: list[str] = field(default_factory=list)
    other_users: dict[str, list[str]] = field(default_factory=dict)  # "class maps_to" -> names
    rows: int | None = None
    sandbox_name: str | None = None
    sample_columns: list[str] = field(default_factory=list)
    sample: list[list] = field(default_factory=list)

    @property
    def name(self) -> str:
        return short(self.node.name)

    @property
    def layer_label(self) -> str:
        if self.dictionary.get("Layer"):
            return self.dictionary["Layer"]
        schema = self.name.split(".")[0].lower() if "." in self.name else ""
        prefix = self.name.split(".")[-1].split("_")[0].lower()
        return LAYER_NAMES.get(schema) or LAYER_NAMES.get(prefix) or (schema.title() if schema else "Tables")

    def score(self) -> tuple[float, list[str]]:
        """A structural importance score and the reasons behind it, strongest first."""
        reasons: list[tuple[float, str]] = []
        if self.measures:
            where = f" on {_names(self.pages, 3)}" if self.pages else ""
            reasons.append((6 + min(len(self.measures), 10) * .5,
                            f"feeds {len(self.measures)} Power BI measure(s){where}"))
        elif self.pages:
            reasons.append((5, f"is used on the report pages {_names(self.pages, 3)}"))
        elif self.bi_tables:
            reasons.append((5, f"is loaded into the Power BI model as {_names(self.bi_tables, 3)}"))
        if self.views:
            reasons.append((2 + len(self.views), f"is read by {len(self.views)} reporting view(s) ({_names(self.views, 3)})"))
        if self.metrics:
            reasons.append((2, f"defines the business metric(s) {_names(self.metrics, 3)}"))
        if len(self.built_from) >= 2:
            reasons.append((2 + min(len(self.built_from), 8) * .4,
                            f"is built from {len(self.built_from)} tables ({_names(self.built_from, 4)})"))
        if self.feeds:
            reasons.append((2 + len(self.feeds), f"is a source for {_names(self.feeds, 4)}"))
        if self.fk_in:
            reasons.append((min(len(self.fk_in), 12) * .8, f"is referenced by {len(self.fk_in)} table(s) ({_names(self.fk_in, 4)})"))
        for label, names in self.other_users.items():
            reasons.append((min(len(names), 6) * .6, f"is used by {label} {_names(names, 3)}"))
        reasons.sort(key=lambda r: -r[0])
        return sum(r[0] for r in reasons), [r[1] for r in reasons]


class _Graph:
    def __init__(self, nodes: list[Node], edges: list[Edge]):
        self.nodes = {n.id: n for n in nodes}
        self.into: dict[str, list[Edge]] = defaultdict(list)
        self.out: dict[str, list[Edge]] = defaultdict(list)
        for e in edges:
            if e.src in self.nodes and e.dst in self.nodes:
                self.into[e.dst].append(e)
                self.out[e.src].append(e)

    def sources(self, nid: str, types: set[str], kinds: set[str] | None = None) -> list[Node]:
        return [self.nodes[e.src] for e in self.into[nid] if e.type in types
                and (kinds is None or self.nodes[e.src].kind in kinds)]

    def targets(self, nid: str, types: set[str], kinds: set[str] | None = None) -> list[Node]:
        return [self.nodes[e.dst] for e in self.out[nid] if e.type in types
                and (kinds is None or self.nodes[e.dst].kind in kinds)]


def _downstream(g: _Graph, p: Profile) -> None:
    """Views (through view chains), metrics, Power BI model tables, measures, pages and reports that use a table."""
    start = p.node.id
    seen, frontier, views = {start}, [start], []
    for _ in range(3):  # a view may read a view that reads the table
        nxt = []
        for nid in frontier:
            for v in g.sources(nid, {"reads"}, TABLE_KINDS):
                if v.id not in seen and v.layer == "data":
                    seen.add(v.id)
                    views.append(v)
                    nxt.append(v.id)
        frontier = nxt
    p.views = [short(v.name) for v in views]
    readers = [start, *[v.id for v in views]]
    p.metrics = [n.name for r in readers for n in g.sources(r, {"reads", "uses"}, {"metric"})]
    bi_tables = [n for r in readers for n in g.sources(r, {"snapshot_of", "reads"}, {"table"}) if n.layer == "bi"]
    p.bi_tables = [n.name for n in bi_tables]
    measures = [m for t in bi_tables for m in g.targets(t.id, {"contains"}, {"measure"})]
    p.measures = [m.name for m in measures]
    bi_columns = [c.id for t in bi_tables for c in g.targets(t.id, {"contains"}, {"column"})]
    visuals = [v for target in [*[m.id for m in measures], *bi_columns] for v in g.sources(target, {"uses"}, {"visual"})]
    pages = [pg for v in visuals for pg in g.sources(v.id, {"contains"}, {"page"})]
    p.pages = [pg.name for pg in pages]
    p.reports = [r.name for pg in pages for r in g.sources(pg.id, {"contains"}, {"report"})]
    skip = {"contains", "mentions", "references", "reads", "snapshot_of", "writes", "checks"}
    for e in g.into[start]:
        src = g.nodes[e.src]
        if e.type in skip or src.kind in TABLE_KINDS | {"column", "metric"}:
            continue
        p.other_users.setdefault(f"{src.kind} ({e.type.replace('_', ' ')})", []).append(src.name)


def _sandboxes(settings: Settings) -> dict[str, object]:
    from eai.sandbox import SandboxDB, SandboxError

    out = {}
    for system, cfg in settings.sandboxes(built_only=True).items():
        try:
            out[system] = (SandboxDB(cfg.database, cfg.max_rows, cfg.timeout_ms, cfg.dialect),
                           set(cfg.sources) | set((cfg.warehouse or {}).get("sources", [])))
        except SandboxError:
            continue
    return out


def _sample(p: Profile, sandbox) -> None:
    db, covered = sandbox
    if covered and p.node.source not in covered:
        return
    by_name = {o["name"].lower(): o for o in db.objects()}
    parts = p.node.name.split(".")
    for candidate in (db.sandbox_name(p.node.name), "_".join(parts[-2:]), ".".join(parts[-2:]), parts[-1]):
        obj = by_name.get(candidate.lower())
        if obj is None:
            continue
        p.rows, p.sandbox_name = obj["rows"], obj["name"]
        try:
            described = db.describe(obj["name"], SAMPLE_ROWS)
        except Exception:  # noqa: BLE001 - a sample is optional; the profile stands without it
            return
        cols = [c["name"] for c in described["columns"]]
        p.sample_columns, p.sample = cols, described.get("sample_rows", [])
        return


def _render_profile(p: Profile) -> str:
    kind = {"table": "SQL table", "view": "SQL view", "materialized_view": "materialized view"}.get(p.node.kind, p.node.kind)
    lines = [f"TABLE PROFILE {p.name} ({kind}, system {p.system})",
             "Generated at ingest from the indexed definition, data dictionary, load statements and lineage graph."]
    head = [f"Layer: {p.layer_label}"]
    if p.dictionary.get("Business area"):
        head.append(f"Business area: {p.dictionary['Business area']}")
    lines.append(" · ".join(head))
    for label in ("Description", "Row grain", "Purpose"):
        if p.dictionary.get(label):
            lines.append(f"{'Grain' if label == 'Row grain' else label}: {_clip(p.dictionary[label], 300)}")
    if p.rows is not None:
        lines.append(f"Rows in the read-only sample database: {p.rows:,} (queryable as `{p.sandbox_name}`)")
    if p.columns:
        lines.append(f"Columns: {_clip(p.columns, 520)}")
    if p.primary_key:
        lines.append(f"Primary key: {', '.join(p.primary_key)}")
    if p.fk_out:
        lines.append(f"References (foreign keys): {_names(p.fk_out, 8)}")
    if p.fk_in:
        lines.append(f"Referenced by {len(p.fk_in)} table(s): {_names(p.fk_in, 8)}")
    if p.loaded_by:
        built = f" from {_names(p.built_from, 8)}" if p.built_from else ""
        lines.append(f"Loaded by {_names(p.loaded_by, 3)}{built}")
    if p.feeds:
        lines.append(f"Source for: {_names(p.feeds, 8)}")
    if p.views:
        lines.append(f"Read by views: {_names(p.views, 8)}")
    if p.metrics:
        lines.append(f"Business metrics: {', '.join(dict.fromkeys(p.metrics))}")
    if p.bi_tables:
        lines.append(f"Power BI model tables: {_names(p.bi_tables, 4)}")
    if p.measures:
        lines.append(f"Power BI measures on those tables: {', '.join(list(dict.fromkeys(p.measures))[:10])}")
    if p.pages:
        reports = f" in report(s) {_names(p.reports, 3)}" if p.reports else ""
        lines.append(f"Report pages: {_names(p.pages, 6)}{reports}")
    for label, names in list(p.other_users.items())[:4]:
        lines.append(f"Used by {label}: {_names(names, 5)}")
    score, reasons = p.score()
    if reasons:
        lines.append("Why it matters (structure): it " + "; it ".join(reasons[:4]) + ".")
    text = "\n".join(lines)
    if p.sample and len(text) < MAX_CHARS - 300:
        cols = p.sample_columns[:8]
        table = ["Sample rows:", "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
        for row in p.sample[:SAMPLE_ROWS]:
            table.append("| " + " | ".join(_clip("" if v is None else v, 24) for v in row[: len(cols)]) + " |")
        text += "\n" + "\n".join(table)
    return text[:MAX_CHARS]


def _passage(source: str, path: str, kind: str, symbol: str, text: str, node_id: str | None = None) -> Passage:
    return Passage(id=f"{source}@generated:{path}", source=source, path=path, layer="data", language="markdown",
                   kind=kind, symbol=symbol, start_line=1, end_line=text.count("\n") + 1, text=text, node_id=node_id)


def _chunks(header: str, lines: list[str]) -> list[str]:
    out, cur = [], [header]
    for line in lines:
        if len("\n".join([*cur, line])) > MAX_CHARS and len(cur) > 1:
            out.append("\n".join(cur))
            cur = [header + " (continued)"]
        cur.append(line)
    out.append("\n".join(cur))
    return out


def _render_catalog(system: str, source: str, profiles: list[Profile]) -> list[Passage]:
    passages = []
    by_layer: dict[str, list[Profile]] = defaultdict(list)
    for p in profiles:
        by_layer[p.layer_label].append(p)
    tables = [p for p in profiles if p.node.kind == "table"]
    views = [p for p in profiles if p.node.kind != "table"]
    reports = sorted({r for p in profiles for r in p.reports})
    areas = sorted({p.dictionary["Business area"] for p in profiles if p.dictionary.get("Business area")})
    overview = [f"DATA CATALOG {system}: overview",
                "Generated at ingest from the indexed SQL definitions, data dictionary and lineage graph.",
                f"{len(tables)} SQL tables and {len(views)} views in {len(by_layer)} layer(s):"]
    for layer, items in sorted(by_layer.items(), key=lambda kv: -len(kv[1])):
        rows = sum(p.rows or 0 for p in items)
        counted = " · " + f"{rows:,} rows in the sample database" if rows else ""
        overview.append(f"- {layer}: {len(items)} objects{counted}, e.g. {_names([p.name for p in items], 4)}")
    if areas:
        overview.append(f"Business areas: {', '.join(areas[:14])}{' …' if len(areas) > 14 else ''}")
    flows = [p for p in profiles if p.built_from]
    if flows:
        overview.append("Load flow (target <- sources):")
        overview += [f"- {_code(p.name)} <- {_names(p.built_from, 5)}" for p in flows[:10]]
    if reports:
        overview.append(f"Power BI reports fed by these tables: {_names(reports, 6)}")
    passages.append(_passage(source, f"catalog/{system}/overview", CATALOG_KIND, f"{system} data catalog",
                             "\n".join(overview)[:MAX_CHARS]))

    ranked = sorted(profiles, key=lambda p: (-p.score()[0], -(p.rows or 0), p.name))
    central = [p for p in ranked if p.score()[0] > 0][:CENTRAL]
    if central:
        lines = [f"DATA CATALOG {system}: central tables",
                 "Ranked by structure, not by an official business list: what an object feeds (views, Power BI "
                 "measures and pages), what it is built from or a source for, and how many tables reference it."]
        for i, p in enumerate(central, 1):
            grain = f" Grain: {_clip(p.dictionary['Row grain'], 90).rstrip('.')}." if p.dictionary.get("Row grain") else ""
            rows = f" {p.rows:,} rows." if p.rows is not None else ""
            lines.append(f"{i}. {_code(p.name)} ({p.layer_label}) — it " + "; it ".join(p.score()[1][:3]) + f".{grain}{rows}")
        for n, text in enumerate(_chunks(lines[0], lines[1:])):
            passages.append(_passage(source, f"catalog/{system}/central-{n + 1}", CATALOG_KIND,
                                     f"{system} central tables", text))

    for layer, items in sorted(by_layer.items()):
        lines = []
        for p in sorted(items, key=lambda p: p.name):
            bits = [p.dictionary.get("Row grain") or p.dictionary.get("Description") or ""]
            if p.rows is not None:
                bits.append(f"{p.rows:,} rows")
            if p.dictionary.get("Business area"):
                bits.append(p.dictionary["Business area"])
            lines.append(f"- {_code(p.name)} — " + " · ".join(_clip(b, 90) for b in bits if b))
        slug = re.sub(r"\W+", "-", layer.lower()).strip("-")
        for n, text in enumerate(_chunks(f"DATA CATALOG {system}: {layer} layer ({len(items)} objects)", lines)):
            passages.append(_passage(source, f"catalog/{system}/{slug}-{n + 1}", CATALOG_KIND,
                                     f"{system} {layer} layer", text))
    return passages


def build_catalog(settings: Settings, nodes: list[Node], edges: list[Edge], passages: list[Passage]) -> list[Passage]:
    """Table profile passages and data catalog passages for every system with SQL tables."""
    g = _Graph(nodes, edges)
    by_passage = {p.id: p for p in passages}
    system_of = {src: system for system, sources in settings.systems().items() for src in sources}
    sandboxes = _sandboxes(settings)

    # Statement-level lineage: written table (schema.table, lower) -> tables that statement reads.
    from eai.connectors.sql import scan

    built_from: dict[tuple[str, str], set[str]] = defaultdict(set)
    for p in passages:
        if p.kind == "statement" and p.layer == "data" and re.search(r"\b(?:INSERT|MERGE)\b", p.text, re.I):
            try:
                found = scan(p.text.split("\n\n", 1)[-1])
            except Exception:  # noqa: BLE001 - one unparsable statement must not stop the catalog
                continue
            for target in found.writes:
                built_from[(system_of.get(p.source, ""), short(target).lower())] |= {
                    short(r) for r in found.reads if short(r).lower() != short(target).lower()}

    profiles: dict[str, Profile] = {}
    for n in nodes:
        if n.kind not in TABLE_KINDS or n.layer != "data" or n.props.get("external") or n.source not in system_of:
            continue
        p = Profile(node=n, system=system_of[n.source])
        p.definition = by_passage.get(n.passage_id) if n.passage_id else None
        if p.definition:
            fields = _fields(p.definition.text)
            p.columns = fields.get("Columns", "")
            p.primary_key = re.findall(r"^\s*\[?(\w+)\]?\s+[^\n,]*\bPRIMARY KEY\b", p.definition.text, re.I | re.M)
        for d in g.sources(n.id, {"mentions"}, {"asset_dictionary"}):
            text = by_passage[d.passage_id].text if d.passage_id in by_passage else ""
            p.dictionary = {**_fields(text), **p.dictionary}
        p.fk_out = [short(t.name) for t in g.targets(n.id, {"references"}, TABLE_KINDS)]
        p.fk_in = [short(s.name) for s in g.sources(n.id, {"references"}, TABLE_KINDS)]
        p.loaded_by = [s.path or s.name for s in g.sources(n.id, {"writes"}) if s.kind not in TABLE_KINDS]
        p.built_from = sorted(built_from.get((p.system, p.name.lower()), set()))
        _downstream(g, p)
        if p.system in sandboxes:
            _sample(p, sandboxes[p.system])
        if p.definition is None and not p.dictionary and p.rows is None:
            continue  # only referenced, never defined: nothing reliable to profile
        profiles[n.id] = p

    by_short = defaultdict(list)
    for p in profiles.values():
        by_short[(p.system, p.name.lower())].append(p)
    for p in profiles.values():
        for src in p.built_from:
            for q in by_short.get((p.system, src.lower()), []):
                q.feeds.append(p.name)

    out: list[Passage] = []
    by_system: dict[str, list[Profile]] = defaultdict(list)
    for p in profiles.values():
        by_system[p.system].append(p)
        out.append(_passage(p.node.source, f"catalog/{p.system}/tables/{p.name}", PROFILE_KIND, p.node.name,
                            _render_profile(p)))
    for system, items in by_system.items():
        if len(items) >= 2:  # one table's profile already is its whole catalog
            out.extend(_render_catalog(system, items[0].node.source, items))
    return out
