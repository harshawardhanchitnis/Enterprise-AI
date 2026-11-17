"""Render asset roles directly from indexed definitions and cited graph relationships."""

from __future__ import annotations

import re

from eai.models import Passage


def _code(name: str) -> str:
    return '`' + name.replace('`', '').replace('\n', ' ') + '`'


def _sentence(text: str) -> str:
    return text.strip().rstrip('.') + '.'


def _field(passage: Passage, label: str) -> str | None:
    return next((line[len(label):].strip() for line in passage.text.splitlines()
                 if line.startswith(label) and 0 < len(line[len(label):].strip()) <= 350), None)


def _label(name: str, scope: dict) -> str:
    # Keep the database qualifier when several estates are selected.
    return '.'.join(name.split('.')[-2:]) if len(scope.get('systems') or []) == 1 else name


def render_sql_inventory(question: str, discovery: dict, handles: dict[str, Passage], graph, scope: dict) -> str | None:
    """For a general table inventory, explain why each asset matters without inventing joins or formulas."""
    assets = discovery.get('selected_assets', [])
    if not assets or discovery.get('asset_type') != 'table' or any(a['layer'] != 'data' for a in assets):
        return None
    # Questions about a filtered subset or other ranking criteria need the full answer pipeline.
    if re.search(r'\b(?:containing|except|excluding|largest|smallest|sort(?:ed)?|rank(?:ed)? by|by row count|'
                 r'\d+ rows|tables? (?:with|without|where|used|that|having)|only (?:show|include))\b',
                 question, re.I):
        return None
    by_id = {p.id: (handle, p) for handle, p in handles.items()}
    indexed = graph.graph if graph is not None else None
    rows = []
    for number, asset in enumerate(assets, 1):
        support = {pid: by_id[pid] for pid in asset['evidence_ids'] if pid in by_id}
        dictionary = next(((h, p) for h, p in support.values() if p.kind == 'asset_dictionary'), None)
        definition = next(((h, p) for h, p in support.values() if p.kind == 'table' and p.layer == 'data'), None)
        node_id = definition[1].node_id if definition else None
        node = indexed.nodes[node_id] if indexed is not None and node_id in indexed else None
        if node is not None and node.get('source') != asset['source']:
            node = None
        facts = []
        if dictionary:
            handle, passage = dictionary
            for label in ('Description:', 'Row grain:'):
                value = _field(passage, label)
                if value:
                    if label == 'Row grain:':
                        facts.append(f'Documented grain is {value[0].lower() + value[1:].rstrip(".")} [{handle}].')
                    else:
                        facts.append(f'{_sentence(value)} [{handle}]')
        if definition and node is not None:
            handle, passage = definition
            columns = [c for c in node.get('props', {}).get('columns', []) if c in passage.text][:5]
            if columns:
                facts.append(f'The SQL definition includes {", ".join(_code(c) for c in columns)} [{handle}].')
            # Direct, verified edges only. Each claim must have that edge's source in this asset's evidence.
            roles = {}
            for src, _, edge in indexed.in_edges(node_id, data=True):
                kind, pid = edge['type'], edge.get('evidence')
                if kind not in {'checks', 'reads', 'writes'} or pid not in support or edge.get('confidence') != 'verified':
                    continue
                source = indexed.nodes[src]
                cite, evidence = support[pid]
                if kind == 'checks' and evidence.kind == 'quality_check':
                    note = next((line for line in evidence.text.splitlines()[1:] if line.strip()), '')
                    label = f'Quality rule {_code(source["name"])}'
                    detail = f' records: “{note.strip().rstrip(".")}”' if 0 < len(note) <= 200 else ' covers this table'
                    roles.setdefault(kind, f'{label}{detail} [{cite}].')
                elif kind == 'reads' and source['kind'] in {'view', 'materialized_view'}:
                    roles.setdefault(kind, f'Reporting view {_code(_label(source["name"], scope))} reads this table [{cite}].')
                elif kind == 'writes' and source['path']:
                    roles.setdefault(kind, f'An indexed load in {_code(source["path"])} writes to this table [{cite}].')
            # Prefer the role in the data flow, then the independent check.
            facts.extend(roles[k] for k in ('reads', 'writes', 'checks') if k in roles)
        if not facts:
            if not dictionary:
                return None
            facts.append(f'The indexed dictionary declares this SQL table and documents its column definitions [{dictionary[0]}].')
        name = _code(_label(asset['symbol'], scope))
        rows.append(f'{number}. {name} — ' + ' '.join(facts))

    intro = f'Here are {len(rows)} SQL tables. I selected them by their indexed dependencies and reporting use, with relevance as a tie-breaker.'
    requested = discovery.get('requested_count')
    if requested and len(rows) < requested:
        intro += f' The available evidence supports {len(rows)} of the {requested} requested entries.'
    elif discovery.get('coverage_limited'):
        intro += f' This answer shows {len(rows)} of {discovery["available_assets"]} indexed tables.'
    return intro + '\n\n' + '\n\n'.join(rows)
