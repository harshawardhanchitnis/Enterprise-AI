"""Explicit, source-backed links from imported BI snapshots to their origin relations."""

import json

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
                                     evidence=pid, confidence='possible', props=provenance))
            for col, target in b.columns.items():
                result.edges.append(Edge(src=bi_id('column', b.model, b.table, col),
                                         dst=node_id('data', 'column', f'{b.relation}.{target}'.lower()), type='snapshot_of',
                                         evidence=pid, confidence='possible', props=provenance))
        return result
