"""Read explicitly structured asset dictionaries and recorded validation artifacts.

These are documentation declarations, not SQL definitions or freshly executed checks. The connector
never turns arbitrary CSV data rows into knowledge, and never invents live counts or business metrics.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections import defaultdict
from pathlib import PurePosixPath

from eai.connectors.base import FileContext, node_id, passage_id
from eai.models import ConnectorResult, Edge, Node, Passage

MAX_TEXT = 8_000_000
MAX_ROWS = 50_000
MAX_COLUMNS = 24
MAX_CELL = 3000


def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _name(value: str) -> str:
    return value.replace("[", "").replace("]", "").strip().casefold()


def _pick(row: dict, *names: str) -> str:
    return next((row[_key(name)].strip() for name in names if row.get(_key(name), "").strip()), "")


def _read_csv(text: str) -> tuple[set[str], list[tuple[dict, int, int]]]:
    if len(text) > MAX_TEXT:
        raise ValueError("Asset dictionary exceeds the 8 MB documentation limit.")
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    fields = {_key(name) for name in reader.fieldnames or []}
    rows = []
    previous = reader.line_num
    for row in reader:
        if len(rows) >= MAX_ROWS:
            raise ValueError("Asset dictionary exceeds the 50,000-row documentation limit.")
        rows.append(({_key(k): (v or "")[:MAX_CELL] for k, v in row.items() if k is not None},
                     previous + 1, reader.line_num))
        previous = reader.line_num
    return fields, rows


def _document(result: ConnectorResult, ctx: FileContext, symbol: str, kind: str, text: str,
              start: int, end: int, index: int, **props) -> str:
    pid = passage_id(ctx.source, ctx.commit, ctx.path, start, end) + f":dictionary-{index}"
    nid = node_id("doc", kind, f"{ctx.source}/{ctx.path}#{index}")
    result.nodes.append(Node(id=nid, kind=kind, layer="doc", source=ctx.source, name=symbol,
                             path=ctx.path, passage_id=pid, props={"declaration": True, **props}))
    result.passages.append(Passage(id=pid, source=ctx.source, path=ctx.path, layer="doc", language="csv" if
                                  ctx.path.casefold().endswith(".csv") else "json", kind=kind, symbol=symbol,
                                  text=text, start_line=start, end_line=end, commit=ctx.commit,
                                  commit_date=ctx.commit_date, node_id=nid))
    return nid


class DataDictionaryConnector:
    name = "asset-dictionary"
    extensions = (".csv",)
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        result = ConnectorResult()
        # Inspect only the header before parsing rows or enforcing dictionary limits. Large ordinary
        # source CSVs are not dictionaries and must continue to be ignored without ingestion errors.
        header = next(csv.reader(io.StringIO(ctx.text.lstrip("\ufeff"))), [])
        fields = {_key(field) for field in header}
        logical_fields = {"sqlservername", "logicalname", "tablename", "sqlobject", "table"}
        # A recognised metadata schema is required: ordinary transactional CSV files are ignored.
        if (fields & logical_fields and fields & {"column", "columnname"} and
                fields & {"sqltype", "datatype", "type"}):
            _, rows = _read_csv(ctx.text)
            return self._assets(ctx, rows)
        if {"modeltable", "measure", "dax"} <= fields:
            _, rows = _read_csv(ctx.text)
            return self._measures(ctx, rows)
        return result

    def _assets(self, ctx: FileContext, rows: list[tuple[dict, int, int]]) -> ConnectorResult:
        groups = defaultdict(list)
        for row, start, end in rows:
            asset = _pick(row, "SQL Server name", "logical name", "table name", "sql object", "table")
            column = _pick(row, "column", "column name")
            if asset and column:
                groups[asset].append((row, start, end))
        result = ConnectorResult()
        index = 0
        for asset, entries in groups.items():
            for offset in range(0, len(entries), MAX_COLUMNS):
                part = entries[offset:offset + MAX_COLUMNS]
                row = part[0][0]
                index += 1
                layer = _pick(row, "layer")
                declared_kind = _pick(row, "object kind", "object type").casefold()
                if declared_kind not in {"table", "view"}:
                    declared_kind = "view" if layer.casefold() in {"reporting", "view", "views"} else "table"
                lines = [f"Declared SQL {declared_kind} `{asset}` — asset dictionary documentation."]
                for label, aliases in (("Layer", ("layer",)), ("Business area", ("area", "domain")),
                                       ("Row grain", ("row grain", "grain")),
                                       ("Description", ("description", "table description")),
                                       ("Physical SQLite name", ("SQLite name", "physical name"))):
                    values = list(dict.fromkeys(_pick(r, *aliases) for r, _, _ in part if _pick(r, *aliases)))
                    if values:
                        lines.append(f"{label}: " + "; ".join(values))
                counts = list(dict.fromkeys(_pick(r, "snapshot row count", "row count") for r, _, _ in part
                                            if _pick(r, "snapshot row count", "row count")))
                if counts:
                    lines.append("Declared snapshot row count (not a live query): " + "; ".join(counts))
                lines.append("Documented columns" + (f" (part {offset // MAX_COLUMNS + 1})" if len(entries) > MAX_COLUMNS else "") + ":")
                for item, _, _ in part:
                    column = _pick(item, "column", "column name")
                    line = f"- {column}: {_pick(item, 'SQL type', 'data type', 'type')}"
                    if foreign := _pick(item, "foreign key", "references"):
                        line += f"; documented foreign key → {foreign}"
                    if description := _pick(item, "column description"):
                        line += f"; {description}"
                    lines.append(line)
                start, end = min(p[1] for p in part), max(p[2] for p in part)
                nid = _document(result, ctx, asset, "asset_dictionary", "\n".join(lines), start, end, index,
                                dictionary_asset=asset, declared_kind=declared_kind, declared_layer=layer,
                                columns=[_pick(r, "column", "column name") for r, _, _ in part])
                result.facts.append({"type": "dictionary_mentions", "node": nid, "asset": asset,
                                     "kind": declared_kind, "passage": result.passages[-1].id})
        return result

    def _measures(self, ctx: FileContext, rows: list[tuple[dict, int, int]]) -> ConnectorResult:
        result = ConnectorResult()
        for index, (row, start, end) in enumerate(rows, 1):
            table, measure = _pick(row, "model table"), _pick(row, "measure")
            if not table or not measure:
                continue
            symbol = f"{table}[{measure}]"
            lines = [f"Declared Power BI measure `{symbol}` — measure dictionary documentation.",
                     f"Model table: {table}", f"DAX: {_pick(row, 'DAX')}"]
            if description := _pick(row, "description"):
                lines.append(f"Business definition: {description}")
            relation = _pick(row, "primary reporting view", "source relation")
            if relation:
                lines.append(f"Declared reporting source: {relation}")
            nid = _document(result, ctx, symbol, "metric_dictionary", "\n".join(lines), start, end, index,
                            dictionary_asset=symbol, model_table=table, measure=measure)
            if relation:
                result.facts.append({"type": "dictionary_mentions", "node": nid, "asset": relation,
                                     "kind": "view", "passage": result.passages[-1].id})
        return result


class ValidationArtifactConnector:
    name = "recorded-validation"
    extensions = (".validation.json", "validation.json")
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        # Restrict the broad suffix to an exact artifact filename; e.g. invalidation.json is not metadata.
        name = PurePosixPath(ctx.path.replace("\\", "/")).name.casefold()
        if name != "validation.json" and not name.endswith(".validation.json"):
            return ConnectorResult()
        if len(ctx.text) > MAX_TEXT:
            raise ValueError("Recorded validation artifact exceeds the 8 MB documentation limit.")
        raw = json.loads(ctx.text)
        if not isinstance(raw, dict):
            return ConnectorResult()
        # Ordinary arbitrary JSON must not be relabelled as executed checks.
        recognized = {"source_tables", "source_rows", "source_row_counts", "warehouse_rows", "view_rows",
                      "object_counts", "reference_totals", "sqlite_checks", "power_bi_checks", "csv_checks",
                      "sql_server_execution", "sql_server_scriptdom", "recorded_at", "generated_at", "snapshot_provenance"}
        if not (set(raw) & recognized):
            return ConnectorResult()
        lines = ctx.text.splitlines()
        result = ConnectorResult()
        date = raw.get("recorded_at") or raw.get("generated_at") or ctx.commit_date or "not recorded"
        # Locate each top-level JSON value using the decoder, avoiding fragile multiline brace counting.
        decoder = json.JSONDecoder()
        cursor = ctx.text.find("{") + 1
        index = 0
        while cursor < len(ctx.text):
            while cursor < len(ctx.text) and ctx.text[cursor] in " \t\r\n,":
                cursor += 1
            if cursor >= len(ctx.text) or ctx.text[cursor] == "}":
                break
            key, after_key = decoder.raw_decode(ctx.text, cursor)
            colon = ctx.text.find(":", after_key)
            value_start = colon + 1
            while ctx.text[value_start].isspace():
                value_start += 1
            value, stop = decoder.raw_decode(ctx.text, value_start)
            start_line, end_line = ctx.text.count("\n", 0, cursor) + 1, ctx.text.count("\n", 0, stop) + 1
            cursor = stop
            if key not in recognized:
                continue
            # Chunk large sections at record boundaries; each record remains line-citable.
            entries = list(value.items()) if isinstance(value, dict) else [(key, value)]
            for offset in range(0, len(entries), MAX_COLUMNS):
                part = entries[offset:offset + MAX_COLUMNS]
                index += 1
                body = [f"Recorded validation artifact: {key}.",
                        f"Artifact/source date: {date}. These are recorded snapshot claims; they were not rerun when the estate was indexed."]
                if key == "reference_totals" and isinstance(raw.get("snapshot_provenance"), dict):
                    body.append("Snapshot provenance: " + self._render(raw["snapshot_provenance"]))
                body.extend(f"{name}: " + self._render(item) for name, item in part)
                _document(result, ctx, f"{ctx.path} > {key}", "validation_snapshot", "\n".join(body),
                          start_line, min(end_line, len(lines)), index, validation_section=key, snapshot=True)
        return result

    @staticmethod
    def _render(value) -> str:
        text = json.dumps(value, ensure_ascii=False)
        return text if len(text) <= MAX_CELL else text[:MAX_CELL] + " … [record truncated]"


def link_dictionary(facts, nodes, keep, systems=None) -> None:
    """Link declarations only to unique existing SQL assets in their configured system.

    Exact database.schema.name and schema.name matches are verified mention links, not verified
    declaration truth. Unqualified unique matches are possible. Ambiguous names remain unlinked.
    """
    for fact in facts:
        if fact.get("type") != "dictionary_mentions" or fact.get("node") not in nodes:
            continue
        owner = nodes[fact["node"]]
        if systems and owner.source not in systems:
            continue
        wanted = systems.get(owner.source) if systems else None
        name = _name(fact["asset"])
        candidates = []
        for node in nodes.values():
            if node.layer != "data" or node.kind not in {"table", "view"}:
                continue
            if wanted is not None and systems.get(node.source) != wanted:
                continue
            if node.kind != fact["kind"]:
                continue
            target = _name(node.name)
            if target == name or target.endswith("." + name):
                candidates.append(node)
        if len(candidates) == 1:
            target = candidates[0]
            keep(Edge(src=owner.id, dst=target.id, type="mentions", evidence=fact["passage"],
                      confidence="verified" if "." in name else "possible",
                      props={"documentation": True, "declaration": True, "mention": fact["asset"]}), target.id)
