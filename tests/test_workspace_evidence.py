import json

from eai.connectors import FileContext
from eai.connectors.powerbi_workspace import WorkspaceConnector, powerbi_inventory
from eai.graph.build import build_graph
from eai.models import Node

WORKSPACE = '11111111-1111-1111-1111-111111111111'
MODEL = '22222222-2222-2222-2222-222222222222'
REPORT1 = '33333333-3333-3333-3333-333333333333'
REPORT2 = '44444444-4444-4444-4444-444444444444'


def inventory():
    return {'workspaces': [{'id': WORKSPACE, 'name': 'Dispatch Analytics',
                           'datasets': [{'id': MODEL, 'name': 'Dispatch Shared Model', 'localModel': 'DispatchCore',
                                         'connectionString': 'private-connection', 'users': ['private-person']}],
                           'reports': [{'id': REPORT1, 'name': 'Parcel Operations', 'datasetId': MODEL,
                                        'localReport': 'ParcelOperationsLocal'},
                                       {'id': REPORT2, 'name': 'Depot Review', 'datasetId': MODEL,
                                        'localReport': 'DepotReviewLocal'}]}]}


def parsed():
    return WorkspaceConnector().parse(FileContext(source='dispatch-inventory', path='dispatch.powerbi.json',
                                                  text=json.dumps(inventory(), indent=2)))


def test_workspace_evidence_explains_definition_identity_and_declared_aliases():
    result = parsed()
    assert len([n for n in result.nodes if n.kind == 'shared_model']) == 1
    assert len([n for n in result.nodes if n.kind == 'workspace_report']) == 2
    model = next(p for p in result.passages if p.kind == 'shared_model')
    assert 'DispatchCore' in model.text and 'same logical semantic model' in model.text
    assert 'not an additional semantic model' in model.text
    reports = [p for p in result.passages if p.kind == 'workspace_report']
    assert all('same logical report' in p.text and 'DispatchCore' in p.text for p in reports)
    assert all('does not verify deployment or live refresh' in p.text for p in [model, *reports])
    assert {n.props['local_report'] for n in result.nodes if n.kind == 'workspace_report'} == {
        'ParcelOperationsLocal', 'DepotReviewLocal'}
    assert next(n for n in result.nodes if n.kind == 'shared_model').props['local_model'] == 'DispatchCore'
    assert 'private-person' not in '\n'.join(p.text for p in result.passages)
    assert 'private-connection' not in '\n'.join(p.text for p in result.passages)


def test_inventory_line_evidence_contains_each_declared_alias():
    result = parsed()
    lines = json.dumps(inventory(), indent=2).splitlines()
    for node in result.nodes:
        alias = node.props.get('local_model') if node.kind == 'shared_model' else node.props.get('local_report')
        if not alias:
            continue
        p = next(p for p in result.passages if p.node_id == node.id)
        assert p.start_line > 0
        assert alias in '\n'.join(lines[p.start_line - 1:p.end_line])


def test_public_scanner_response_keeps_local_aliases_private_by_default():
    public = json.dumps(powerbi_inventory(inventory()))
    assert all(private not in public for private in ('DispatchCore', 'ParcelOperationsLocal', 'private-person', 'private-connection'))
    explicit = json.dumps(powerbi_inventory(inventory(), include_local=True))
    assert 'DispatchCore' in explicit and 'ParcelOperationsLocal' in explicit
    assert 'private-person' not in explicit and 'private-connection' not in explicit


def test_declared_local_identity_only_links_within_the_configured_system():
    result = parsed()
    definition = Node(id='bi:model:DispatchCore', layer='bi', kind='model', name='DispatchCore',
                      source='dispatch-local', path='DispatchCore.SemanticModel/definition/model.tmdl')
    nodes = [*result.nodes, definition]
    _, edges = build_graph(nodes, result.edges, result.facts,
                           {'dispatch-inventory': 'dispatch', 'dispatch-local': 'dispatch'})
    assert any(e.type == 'using_definition' and e.dst == definition.id for e in edges)
    _, wrong = build_graph(nodes, result.edges, result.facts,
                           {'dispatch-inventory': 'dispatch', 'dispatch-local': 'other-estate'})
    assert not any(e.type == 'using_definition' and e.dst == definition.id for e in wrong)


def test_legacy_connections_remain_possible_and_do_not_claim_verified_liveness():
    result = WorkspaceConnector().parse(FileContext(source='legacy', path='Operations/ParcelOps.Report/connections.json',
        text=json.dumps({'RemoteArtifacts': [{'DatasetId': MODEL}]})))
    report = next(p for p in result.passages if p.kind == 'workspace_report')
    assert 'declared remote-model connection' in report.text
    assert 'inferred' in report.text and 'verify an active connection' in report.text
    node = next(n for n in result.nodes if n.kind == 'workspace_report')
    assert node.props['connection_verified'] is False and node.props['definition_inferred'] is True
    assert next(e for e in result.edges if e.type == 'using_definition').confidence == 'possible'
