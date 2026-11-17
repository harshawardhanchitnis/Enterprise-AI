import asyncio
import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from eai.answer.citations import review_support
from eai.api.main import create_app
from eai.config import PROJECT_ROOT, FilterDimension, SandboxConfig
from eai.named_filters import resolve, verify
from eai.runtime import build_runtime
from eai.sandbox import SandboxDB, SandboxError


@pytest.fixture
def distribution(tmp_path):
    path = tmp_path / 'distribution.sqlite'
    with sqlite3.connect(path) as conn:
        conn.executescript('''
        CREATE TABLE depot (depot_code TEXT PRIMARY KEY, title TEXT);
        CREATE TABLE shipments (depot_code TEXT, cartons INT);
        INSERT INTO depot VALUES ('RC', 'River Crossing'), ('SB', 'South Bank');
        INSERT INTO shipments VALUES ('RC', 19), ('SB', 27);
        ''')
    db = SandboxDB(path, dialect='sqlite')
    return db, FilterDimension('depot', 'depot_code', 'title', ['shipments.depot_code'])


def test_named_key_and_label_filters_in_a_non_cedarline_schema(distribution):
    db, dim = distribution
    filters = resolve(db, 'How many cartons shipped from River Crossing?', [dim])
    assert [f.key for f in filters] == ['RC']
    for sql in (
        "SELECT SUM(cartons) FROM shipments WHERE depot_code = 'RC'",
        "SELECT SUM(cartons) FROM shipments s JOIN depot d ON d.depot_code = s.depot_code WHERE d.title = 'River Crossing'",
    ):
        verify(db, db.check(sql), filters)
        assert db.select(sql).rows == [[19]]
    for sql in (
        'SELECT SUM(cartons) FROM shipments',
        "SELECT SUM(cartons) FROM shipments WHERE depot_code = 'SB'",
        "SELECT SUM(cartons) FROM shipments WHERE depot_code = 'RC' OR cartons > 0",
        "SELECT SUM(cartons) FROM shipments s JOIN depot d ON 1=1 WHERE d.title = 'River Crossing'",
    ):
        with pytest.raises(SandboxError, match='requested named filter'):
            verify(db, db.check(sql), filters)


def test_named_filter_ambiguity_and_exclusion_are_explicit(distribution):
    db, dim = distribution
    with pytest.raises(SandboxError, match='multiple lookup values'):
        resolve(db, 'Compare River Crossing and South Bank', [dim])
    with pytest.raises(SandboxError, match='supports inclusion'):
        resolve(db, 'Count shipments except River Crossing', [dim])


def test_data_service_repairs_the_wrong_filter_before_any_rows_are_read(distribution, mini_settings):
    from eai.data_answers import DataAnswerService

    db, dim = distribution
    cfg = replace(mini_settings, sandbox=SandboxConfig(database=db.database, system='dispatch', dialect='sqlite',
                                                      filter_dimensions=[dim]), extra_sandboxes=[])

    class Planner:
        last_call = {}

        def __init__(self):
            self.replies = iter([
                json.dumps({'sql': "SELECT SUM(cartons) AS cartons FROM shipments WHERE depot_code = 'SB'"}),
                json.dumps({'sql': "SELECT SUM(cartons) AS cartons FROM shipments WHERE depot_code = 'RC'"}),
                'River Crossing shipped 19 cartons [Q1].',
            ])

        async def complete(self, messages, temperature, max_tokens):
            return next(self.replies)

    service = DataAnswerService(cfg, Planner())
    answer = asyncio.run(service.ask('How many cartons shipped from River Crossing?', 'dispatch'))
    assert answer.status == 'verified' and answer.rows == [[19]] and answer.checked_filters == ['River Crossing']
    assert len(answer.attempts) == 2 and answer.attempts[0]['code'] == 'missing_named_filter'
    # The same validator is used by the Agent team's raw run_select hook.
    with pytest.raises(SandboxError, match='requested named filter'):
        service.validate_query('SELECT SUM(cartons) FROM shipments', 'dispatch', 'Cartons from River Crossing')


def test_verified_filters_fall_back_to_rows_when_the_writer_repeats_an_untraced_number(distribution, mini_settings):
    from eai.data_answers import DataAnswerService

    db, dimension = distribution
    cfg = replace(mini_settings, sandbox=SandboxConfig(database=db.database, system='dispatch', dialect='sqlite',
                                                      filter_dimensions=[dimension]), extra_sandboxes=[])

    class Writer:
        replies = iter([
            json.dumps({'sql': "SELECT SUM(cartons) AS cartons FROM shipments WHERE depot_code = 'RC'"}),
            'Depot 99 shipped 19 cartons [Q1].',
            'The answer for depot 99 is 19 cartons [Q1].',
        ])

        async def complete(self, messages, temperature, max_tokens):
            return next(self.replies)

    answer = asyncio.run(DataAnswerService(cfg, Writer()).ask('How many cartons shipped from River Crossing?', 'dispatch'))
    assert answer.rows == [[19]] and answer.status == 'verified' and not answer.untraced
    assert 'River Crossing' in answer.text and 'cartons: 19' in answer.text and '99' not in answer.text


def test_ask_inline_graph_uses_selected_estate_and_understands_followup(indexed):
    settings, _ = indexed
    runtime = build_runtime(settings, reranker=None, llm=None)
    store = runtime.graph.graph
    from eai.workspaces import estate_overview

    system = next(name for name, sources in settings.systems().items()
                  if estate_overview(runtime.graph, set(sources))['nodes'])
    with TestClient(create_app(runtime)) as client:
        for body in ({'query': 'Show an architecture diagram for this dataset', 'systems': [system]},
                     {'query': 'Can you generate one?', 'systems': [system],
                      'history': [{'role': 'user', 'content': 'Draw an architecture diagram'}]}):
            response = client.post('/api/chat', json=body)
            events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
            # A diagram request is answered like any question (here without a model), scoped to the chosen
            # system, and still links that system's estate lineage.
            assert events[-1]['architecture'] == {'system': system}
            assert events[-1]['model'] == 'extractive-fallback' and events[-1]['final_text']
            assert events[0]['scope']['systems'] == [system]
        overview = client.get('/api/graph/estate', params={'system': system}).json()
        assert overview['nodes'] and all(store.nodes[n['id']]['source'] in settings.systems()[system]
                                         for n in overview['nodes'])


def test_support_reviewer_receives_only_actual_cited_excerpt():
    class Reviewer:
        async def complete(self, messages, **kwargs):
            evidence = messages[-1]['content']
            assert 'region_code VARCHAR' in evidence and '418 rows' not in evidence
            return '{"supported": false, "problems": ["The column definition does not support the row count."]}'

    result = asyncio.run(review_support('It has hundreds of rows [S1].', {'cited': [{'handle': 'S1'}], 'unknown': []},
                                       {'S1': 'region_code VARCHAR', 'S2': '418 rows'}, Reviewer(),
                                       Path(PROJECT_ROOT) / 'prompts/agents/verifier.yaml'))
    assert result['status'] == 'unsupported' and result['problems']


def test_ask_corrects_an_unsupported_draft_once_and_reports_review(indexed):
    class Writer:
        name = 'test-reviewer'
        last_call = {}

        def __init__(self):
            self.replies = iter([
                '{"supported": false, "problems": ["The cited schema has no total row count."]}',
                'A customer phone relation is described in the supplied source [S1].',
                '{"supported": true, "problems": []}',
            ])

        async def stream(self, messages, temperature, max_tokens):
            yield 'The customer phone table has 999 rows [S1].'

        async def complete(self, messages, temperature, max_tokens):
            return next(self.replies)

    settings, _ = indexed
    with TestClient(create_app(build_runtime(settings, reranker=None, llm=Writer()))) as client:
        response = client.post('/api/chat', json={'query': 'Where are customer phones stored?'})
    results = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
    done = results[-1]
    assert '999' not in done['final_text'] and done['citations']['support']['status'] == 'supported'


def test_literal_view_and_snapshot_binding_between_non_cedarline_assets():
    from eai.connectors import FileContext, connector_for
    from eai.graph.build import build_graph
    from eai.models import Node

    sql = "EXEC sys.sp_executesql N'CREATE VIEW [bi].[dispatch_summary] AS SELECT 1 AS [cartons];';"
    parsed = connector_for('steps.sql').parse(FileContext(source='sql', path='steps.sql', text=sql, sql_dialect='tsql',
                                                          database='logistics'))
    assert any(n.name == 'logistics.bi.dispatch_summary' and n.kind == 'view' for n in parsed.nodes)
    text = json.dumps({'bindings': [{'model': 'Dispatch', 'table': 'Volume', 'relation': 'logistics.bi.dispatch_summary',
                                    'columns': {'cartons': 'cartons'}}]})
    snapshots = connector_for('origin.snapshot.json').parse(FileContext(source='snapshot', path='origin.snapshot.json', text=text))
    nodes = [*parsed.nodes, Node(id='bi:table:Dispatch/Volume', kind='table', layer='bi', source='bi', name='Volume'),
             Node(id='bi:column:Dispatch/Volume.cartons', kind='column', layer='bi', source='bi', name='Volume[cartons]')]
    _, edges = build_graph(nodes, snapshots.edges, [], {'sql': 'dispatch', 'bi': 'dispatch', 'snapshot': 'dispatch'})
    assert len(edges) == 2 and all(e.type == 'snapshot_of' and e.confidence == 'possible' for e in edges)
    _, other_edges = build_graph(nodes, snapshots.edges, [], {'sql': 'dispatch', 'bi': 'dispatch', 'snapshot': 'other'})
    assert not other_edges


def test_trace_keeps_sql_statements_separate_in_both_directions(tmp_path):
    from eai.connectors import FileContext, connector_for
    from eai.graph.build import build_graph
    from eai.graph.store import GraphStore
    from eai.workspaces import operational_trace

    sql = '''CREATE TABLE raw.shipments (cartons INT);
    CREATE TABLE raw.alerts (code INT);
    CREATE TABLE dw.shipments (cartons INT);
    CREATE TABLE dw.alerts (code INT);
    INSERT INTO dw.shipments SELECT cartons FROM raw.shipments;
    INSERT INTO dw.alerts SELECT code FROM raw.alerts;'''
    result = connector_for('loads.sql').parse(FileContext(source='dispatch', path='loads.sql', text=sql,
                                                          sql_dialect='tsql', database='logistics'))
    nodes, edges = build_graph(result.nodes, result.edges, result.facts, {'dispatch': 'dispatch'})
    graph = GraphStore(f'sqlite:///{tmp_path / "graph.sqlite"}')
    graph.replace_all(nodes, edges)
    for start, direction, target in [('dw.shipments', 'upstream', 'raw.shipments'),
                                     ('raw.shipments', 'downstream', 'dw.shipments')]:
        trace = operational_trace(graph, f'data:table:logistics.{start}', direction, sources={'dispatch'})
        names = {node['name'] for node in trace['nodes']}
        assert f'logistics.{target}' in names
        assert 'logistics.raw.alerts' not in names and 'logistics.dw.alerts' not in names
