"""Explicit, source-backed links from imported BI snapshots to their origin relations."""

import base64
import binascii
import csv
import io
import json
import re
import zlib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from eai.connectors.base import FileContext, anchor_passage_id, node_id
from eai.connectors.powerbi_model import bi_id
from eai.models import ConnectorResult, Edge, Passage


class Binding(BaseModel):
    model_config = ConfigDict(extra='forbid')

    model: str = Field(min_length=1)
    table: str = Field(min_length=1)
    relation: str = Field(min_length=1)
    relation_kind: str = Field(default='view', pattern='^(view|table)$')
    columns: dict[str, str] = Field(default_factory=dict)
    export_csv: str | None = None


class SnapshotConnector:
    name = 'snapshot-provenance'
    extensions = ('.snapshot.json',)
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        result = ConnectorResult()
        provenance = {'declaration_source': ctx.source}
        for index, entry in enumerate(json.loads(ctx.text)['bindings'], 1):
            b = Binding.model_validate(entry)
            table = bi_id('table', b.model, b.table)
            identity = f'{b.model}/{b.table} -> {b.relation}'
            pid = anchor_passage_id(ctx.source, ctx.commit, ctx.path, f'binding={index}')
            text = f'{b.model}/{b.table} is an imported snapshot of {b.relation}. The binding declares snapshot provenance.'
            if b.columns:
                text += '\nColumn bindings: ' + ', '.join(f'{col} → {target}' for col, target in b.columns.items())
            result.passages.append(Passage(id=pid, source=ctx.source, path=ctx.path, layer='bi', language='json',
                                           kind='snapshot_binding', symbol=identity, start_line=0, end_line=0,
                                           commit=ctx.commit, commit_date=ctx.commit_date, text=text, node_id=table))
            result.edges.append(Edge(src=table, dst=node_id('data', b.relation_kind, b.relation.lower()), type='snapshot_of',
                                     evidence=pid, confidence='possible', props={**provenance,
                                                **({"export_csv": b.export_csv} if b.export_csv else {})}))
            for col, target in b.columns.items():
                result.edges.append(Edge(src=bi_id('column', b.model, b.table, col),
                                         dst=node_id('data', 'column', f'{b.relation}.{target}'.lower()), type='snapshot_of',
                                         evidence=pid, confidence='possible', props=provenance))
        return result


# The offline sample embeds the contents of its bound CSV inside M. Decode only that fixed form.
_MAX_SNAPSHOT = 8_000_000


@dataclass(frozen=True)
class SnapshotRows:
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    line: int


def csv_rows(text: str, line: int = 1) -> SnapshotRows:
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff")))
    columns = tuple(next(reader, []))
    if not columns or len(set(columns)) != len(columns):
        raise ValueError("The snapshot has missing or ambiguous CSV headers.")
    rows = tuple(tuple(row) for row in reader)
    if any(len(row) != len(columns) for row in rows):
        raise ValueError("The snapshot has rows with an unexpected column count.")
    return SnapshotRows(columns, rows, line)


def read_embedded(text: str) -> SnapshotRows:
    """Decode the supported promoted-header, typed CSV partition with bounded decompression."""
    match = re.search(r'(?s)\bEncoded\s*=\s*Text\.Combine\(\s*\{((?:\s*"[A-Za-z0-9+/=]+"\s*,?)+)\s*\}\s*\)', text)
    if not match or not re.search(r'\bBinary\.Decompress\s*\(\s*Binary\.FromText\s*\(\s*Encoded\s*,'
                                  r'\s*BinaryEncoding\.Base64\s*\)\s*,\s*Compression\.Deflate\s*\)', text):
        raise ValueError("The supported embedded CSV partition is unavailable.")
    parts = re.findall(r'"([A-Za-z0-9+/=]+)"', match[1])
    if sum(map(len, parts)) > _MAX_SNAPSHOT:
        raise ValueError("The encoded snapshot exceeds the verification limit.")
    # These steps affect interpretation, not the records. Any other transformation needs a separate reader.
    ops = re.findall(r'\b(?:Table|Csv|Binary|Text)\.\w+\s*\(', text[match.start():])
    allowed = {"Text.Combine", "Binary.Decompress", "Binary.FromText", "Csv.Document", "Table.PromoteHeaders",
               "Table.ReplaceValue", "Table.ColumnNames", "Table.TransformColumnTypes"}
    if set(op.strip().removesuffix("(").strip() for op in ops) - allowed \
            or not all(op in text[match.start():] for op in ("Csv.Document", "Table.PromoteHeaders")):
        raise ValueError("The CSV partition has unsupported transformations.")
    try:
        data = base64.b64decode("".join(parts), validate=True)
        inflater = zlib.decompressobj(-15)
        raw = inflater.decompress(data, _MAX_SNAPSHOT + 1)
        if not inflater.eof or inflater.unused_data or len(raw) > _MAX_SNAPSHOT:
            raise ValueError("The embedded CSV exceeds the limit or has an incomplete stream.")
        return csv_rows(raw.decode("utf-8"), text.count("\n", 0, match.start()) + 1)
    except (binascii.Error, zlib.error, UnicodeError, csv.Error) as exc:
        raise ValueError("The embedded CSV could not be decoded.") from exc


def source_file(settings, source: str, relative: str) -> Path:
    root = settings.source(source).path.resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError("The snapshot file is outside the indexed source.")
    return path


def bound_snapshot(runtime, table_id: str) -> tuple[SnapshotRows, str, dict]:
    """Return the embedded file and the unique graph-bound SQL origin."""
    graph = runtime.graph.graph
    table = graph.nodes[table_id]
    relations = [(target, edge) for _, target, edge in graph.out_edges(table_id, data=True)
                 if edge["type"] == "snapshot_of" and graph.nodes[target].get("kind") in {"table", "view"}]
    if len(relations) != 1:
        raise ValueError("There is no unique snapshot-to-SQL binding for this model table.")
    target, edge = relations[0]
    path = source_file(runtime.settings, table["source"], table["path"])
    if path.suffix.casefold() != ".tmdl" or path.stat().st_size > _MAX_SNAPSHOT:
        raise ValueError("The bound table is unavailable as a supported TMDL snapshot.")
    return read_embedded(path.read_text(encoding="utf-8-sig")), target, edge


def compare_export(runtime, table_id: str) -> dict:
    embedded, target, edge = bound_snapshot(runtime, table_id)
    relation = runtime.graph.graph.nodes[target]
    filename = relation["name"].rsplit(".", 1)[-1] + ".csv"
    relative = edge.get("props", {}).get("export_csv") or f"BI Export/{filename}"
    path = source_file(runtime.settings, relation["source"], relative)
    if path.stat().st_size > _MAX_SNAPSHOT:
        raise ValueError("The bound CSV export exceeds the verification limit.")
    exported = csv_rows(path.read_text(encoding="utf-8-sig"))
    a, b = Counter(embedded.rows), Counter(exported.rows)
    same = embedded.columns == exported.columns
    changes = sum((a - b).values()) + sum((b - a).values())
    return {"status": "match" if same and not changes else "mismatch", "embedded_rows": len(embedded.rows),
            "exported_rows": len(exported.rows), "same_columns": same, "unmatched_rows": changes,
            "export": relative, "line": embedded.line}
