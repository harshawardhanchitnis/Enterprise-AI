import json

import pytest

from eai.answer.citations import check_citations
from eai.answer.report_consumers import discover_report_consumers, render_report_consumers
from eai.connectors.base import FileContext
from eai.connectors.powerbi_workspace import WorkspaceConnector
from eai.graph.store import GraphStore
from eai.models import Edge, Node
from eai.retrieval.stores import PassageStore


@pytest.fixture
def export(tmp_path):
    def identity(n):
        return f'00000000-0000-4000-8000-{n:012}'

    home, remote, dataset = identity(1), identity(2), identity(3)
    result = WorkspaceConnector().parse(FileContext(source='scanner', path='warehouse.powerbi.json', text=json.dumps({
        'workspaces': [
            {'id': home, 'name': 'Logistics Operations',
             'datasets': [{'id': dataset, 'name': 'Dispatch Metrics Model', 'localModel': 'DispatchMetrics'}],
             'reports': [{'id': identity(4), 'name': 'Dispatch Daily', 'localReport': 'DispatchDaily', 'datasetId': dataset}]},
            {'id': remote, 'name': 'Planning', 'datasets': [], 'reports': [
                {'id': identity(5), 'name': 'Allocation Review', 'datasetId': dataset, 'datasetWorkspaceId': home},
            ]},
        ],
    }, indent=2)))
    graph = GraphStore(f'sqlite:///{tmp_path / "models.sqlite"}')
    model = Node(id='bi:model:DispatchMetrics', layer='bi', kind='model', source='reports', name='DispatchMetrics')
    local_report = Node(id='bi:report:DispatchDaily', layer='bi', kind='report', source='reports', name='DispatchDaily')
    other = Node(id='bi:workspace_report:unrelated', layer='bi', kind='workspace_report', source='outside', name='Outside Report')
    result.nodes += [model, local_report, other]
    result.edges += [Edge(src=local_report.id, dst=model.id, type='uses'),
                     Edge(src=other.id, dst=f'bi:shared_model:{dataset}', type='uses')]
    graph.replace_all(result.nodes, result.edges)
    return graph, PassageStore(result.passages), result


def test_report_consumers_lists_scoped_workspace_instances_with_export_citations(export):
    graph, store, _ = export
    question = 'Which reports use the shared Dispatch Metrics semantic model, including reports in another workspace?'
    result = discover_report_consumers(graph, question, {'scanner', 'reports'}, store)
    assert result.model_name == 'Dispatch Metrics Model'
    assert [(r.name, r.workspace, r.cross_workspace) for r in result.reports] == [
        ('Dispatch Daily', 'Logistics Operations', False), ('Allocation Review', 'Planning', True),
    ]
    handles = {f'S{i}': p for i, p in enumerate(result.passages, 1)}
    response = render_report_consumers(result, handles)
    assert '**Allocation Review** in **Planning** (cross-workspace connection)' in response
    assert 'DispatchDaily' not in response and 'Outside Report' not in response
    citations = check_citations(response, handles)
    assert citations['coverage'] == 1.0 and len(citations['cited']) == 3
    assert all(c['path'] == 'warehouse.powerbi.json' and c['start_line'] > 0 for c in citations['cited'])


def test_local_definition_alias_resolves_to_one_workspace_model(export):
    graph, store, _ = export
    result = discover_report_consumers(graph, 'Which reports use the `DispatchMetrics` model?', {'scanner', 'reports'}, store)
    assert result is not None and result.model_name == 'Dispatch Metrics Model'


@pytest.mark.parametrize('name', ['`DispatchMetrics`', '`Dispatch Metrics Model`'])
def test_accepts_a_model_name_after_an_explicit_model_prefix(export, name):
    graph, store, _ = export
    result = discover_report_consumers(graph, f'Which reports are using the semantic model named {name}?', {'scanner'}, store)
    assert result is not None and result.model_name == 'Dispatch Metrics Model'


def test_unscoped_or_ambiguous_names_do_not_fall_back_to_one_graph_match(export):
    graph, store, result = export
    duplicate = Node(id='bi:shared_model:other', kind='shared_model', layer='bi', name='Dispatch Metrics Model', source='outside')
    graph.replace_all([*result.nodes, duplicate], result.edges)
    query = 'Which reports use the Dispatch Metrics Model?'
    assert discover_report_consumers(graph, query, None, store) is None
    assert discover_report_consumers(graph, query, set(), store) is None
    assert discover_report_consumers(graph, query, {'scanner'}, store) is not None


@pytest.mark.parametrize('question', [
    'Which reports use the SQL table analytics.dispatch_metrics?',
    'Which reports use raw.model?',
    'What SQL tables are used by the Dispatch Metrics Model?',
    'Which reports use the Dispatch Metrics Warehouse Model?',
    'Tell me what the Dispatch Metrics Model does.',
])
def test_focused_lookup_does_not_handle_other_question_types(export, question):
    graph, store, _ = export
    assert discover_report_consumers(graph, question, {'scanner'}, store) is None


def test_render_requires_the_actual_relation_and_workspace_evidence_after_guarding(export):
    graph, store, _ = export
    result = discover_report_consumers(graph, 'Which reports use the Dispatch Metrics Model?', {'scanner'}, store)
    handles = {f'S{i}': p for i, p in enumerate(result.passages, 1)}
    remote = handles['S3']
    handles['S3'] = remote.model_copy(update={'text': 'Power BI report Allocation Review in workspace Planning. [removed]'})
    assert render_report_consumers(result, handles) is None


def test_lookup_rejects_report_edges_without_citable_export_evidence(export):
    graph, store, fixture = export
    store = PassageStore([p for p in fixture.passages if p.symbol != 'Allocation Review'])
    assert discover_report_consumers(graph, 'Which reports use the Dispatch Metrics Model?', {'scanner'}, store) is None
