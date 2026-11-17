"""Cited reverse lookup for reports that directly reference one exported Power BI model."""

from __future__ import annotations

import re
from dataclasses import dataclass

from eai.graph.store import GraphStore
from eai.models import Passage
from eai.retrieval.stores import PassageStore

_QUESTION = re.compile(
    r"^(?:please\s+)?(?:which|what|(?:list|identify|show me)(?:\s+(?:the|all))*)\s+(?:power\s+bi\s+)?reports?\s+"
    r"(?:uses?|(?:are\s+)?using|consumes?|shares?|(?:are\s+)?connected\s+to|depends?\s+on)\s+(.+)$", re.I,
)
_TAIL = re.compile(r"\s*(?:,|\b(?:including reports?|across workspaces|even in|in another workspace)\b)", re.I)
_MODEL_SUFFIX = re.compile(r"\s+(?:(?:semantic\s+)?model|dataset)$", re.I)
_MODEL_PREFIX = re.compile(r"^(?:semantic model|model|dataset)(?:\s+named)?\s+", re.I)
_QUALIFIER = re.compile(r"^(?:the|shared|power\s+bi)\s+", re.I)
_MARKDOWN = re.compile(r"([\\`*_\[\]<>])")


@dataclass(frozen=True)
class ReportConsumer:
    name: str
    workspace: str
    cross_workspace: bool
    evidence_id: str


@dataclass(frozen=True)
class ReportConsumers:
    model_name: str
    model_workspace: str
    model_evidence_id: str
    reports: tuple[ReportConsumer, ...]
    passages: tuple[Passage, ...]


def _normal(text: str) -> str:
    return ' '.join(text.split()).casefold()


def _subject(question: str) -> set[str]:
    match = _QUESTION.fullmatch(question.strip())
    if match is None:
        return set()
    name = _TAIL.split(match[1], maxsplit=1)[0].strip().rstrip('?.!').strip()
    # Drop descriptors around a name while preserving punctuation inside qualified identifiers.
    while prefix := _QUALIFIER.match(name):
        name = name[prefix.end():]
    name = _normal(name.replace('`', '').strip('"\''))
    names = {name} if _MODEL_SUFFIX.search(name) else set()
    if prefix := _MODEL_PREFIX.match(name):
        names.add(name[prefix.end():].strip('"\''))
    return names | {_MODEL_SUFFIX.sub('', candidate) for candidate in names}


def _in_scope(node: dict, sources: set[str] | None) -> bool:
    return sources is None or node.get('source') in sources


def _model_aliases(graph, model_id: str, model: dict, sources: set[str] | None) -> set[str]:
    name = model.get('name', '')
    aliases = {name, _MODEL_SUFFIX.sub('', name)}
    if local_alias := model.get('props', {}).get('local_model'):
        aliases.add(local_alias)
    for _, target, edge in graph.out_edges(model_id, data=True):
        definition = graph.nodes[target]
        if (edge['type'] == 'using_definition' and edge['confidence'] == 'verified'
                and definition.get('kind') == 'model' and _in_scope(definition, sources)
                and edge.get('props', {}).get('definition_source', model.get('source')) == model.get('source')):
            aliases.add(definition['name'])
    return {_normal(alias) for alias in aliases if alias}


def _passage(store: PassageStore, evidence_id: str | None, node_id: str, node: dict,
             sources: set[str] | None) -> Passage | None:
    passage = store.by_id.get(evidence_id)
    if (passage is not None and passage.node_id == node_id and passage.source == node.get('source')
            and passage.kind == node.get('kind') and (sources is None or passage.source in sources)):
        return passage
    return None


def discover_report_consumers(graph: GraphStore | None, question: str, sources: set[str] | None,
                              store: PassageStore) -> ReportConsumers | None:
    """Find one named model and its cited workspace reports using direct, scoped graph edges."""
    candidates = _subject(question)
    if graph is None or not candidates:
        return None
    network = graph.graph
    matches = []
    for model_id, model in network.nodes(data=True):
        if model.get('kind') != 'shared_model' or not _in_scope(model, sources):
            continue
        if candidates & _model_aliases(network, model_id, model, sources):
            matches.append((model_id, model))
    if len(matches) != 1:
        return None
    model_id, model = matches[0]
    model_props = model.get('props', {})
    model_workspace = model_props.get('workspace')
    model_passage = _passage(store, model.get('passage_id'), model_id, model, sources)
    if model_props.get('external') or not model_workspace or model_passage is None:
        return None

    rows = []
    for report_id, _, edge in network.in_edges(model_id, data=True):
        report = network.nodes[report_id]
        if edge['type'] != 'uses' or report.get('kind') != 'workspace_report' or not _in_scope(report, sources):
            continue
        props = report.get('props', {})
        workspace = props.get('workspace')
        passage = _passage(store, edge.get('evidence'), report_id, report, sources)
        if edge['confidence'] != 'verified' or not workspace or passage is None:
            return None
        cross_workspace = bool(props.get('cross_workspace'))
        rows.append((ReportConsumer(report['name'], workspace, cross_workspace, passage.id), passage))
    if not rows:
        return None
    rows.sort(key=lambda pair: (pair[0].cross_workspace, _normal(pair[0].workspace), _normal(pair[0].name)))
    return ReportConsumers(model['name'], model_workspace, model_passage.id,
                           tuple(row for row, _ in rows), (model_passage, *(passage for _, passage in rows)))


def _supports(passage: Passage, sentence: str) -> bool:
    # These are exact assertions generated by the workspace connector from the export fields.
    return _normal(sentence) in _normal(passage.text)


def _label(text: str) -> str:
    return _MARKDOWN.sub(r'\\\1', ' '.join(text.split()))


def render_report_consumers(result: ReportConsumers, handles: dict[str, Passage]) -> str | None:
    """Render only assertions still present in the supplied guard-cleaned excerpts."""
    identified = {p.id: (handle, p) for handle, p in handles.items()}
    model_handle, model = identified.get(result.model_evidence_id, (None, None))
    if model is None or not _supports(model, f'Power BI semantic model {result.model_name} in workspace {result.model_workspace}.'):
        return None
    lines = [f'The indexed Power BI inventory records the semantic model **{_label(result.model_name)}** in '
             f'**{_label(result.model_workspace)}** [{model_handle}].', '']
    for report in result.reports:
        handle, excerpt = identified.get(report.evidence_id, (None, None))
        if excerpt is None or not _supports(excerpt, f'Power BI report {report.name} in workspace {report.workspace}.'):
            return None
        if not _supports(excerpt, f'Uses semantic model {result.model_name} in {result.model_workspace}.'):
            return None
        qualifier = ''
        if report.cross_workspace:
            if not _supports(excerpt, 'The report connects to a shared model across workspaces.'):
                return None
            qualifier = ' (cross-workspace connection)'
        lines.append(f'- **{_label(report.name)}** in **{_label(report.workspace)}**{qualifier} [{handle}].')
    return '\n'.join(lines)
