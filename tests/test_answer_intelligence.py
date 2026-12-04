import json

from fastapi.testclient import TestClient

from eai.answer.grain import render_foreign_keys, render_grain
from eai.answer.overview import render_bi_storage
from eai.answer.planning import build_assistant_messages, check_coverage
from eai.answer.prompt import PromptTemplate
from eai.answer.snapshot import render_snapshot_totals
from eai.api.main import create_app
from eai.config import PROJECT_ROOT, RetrievalConfig
from eai.models import Passage
from eai.retrieval.hybrid import HybridRetriever
from eai.retrieval.stores import BM25Index, PassageStore
from eai.runtime import build_runtime


def asset(n, source='shop'):
    return Passage(id=f'{source}/{n}', source=source, path='schema.sql', layer='data', language='sql', kind='table',
                   symbol=f'raw.table_{n:02d}', start_line=n + 1, end_line=n + 1,
                   text=f'SQL TABLE raw.table_{n:02d}\nColumns: id INT, cartons INT\n' + 'column definition\n' * 300)


def test_balanced_context_keeps_every_requested_asset_and_exact_review_windows():
    handles = {f'S{n + 1}': asset(n) for n in range(10)}
    visible = {}
    template = PromptTemplate.load(PROJECT_ROOT / 'prompts/answer_assistant.yaml')
    messages = build_assistant_messages(template, 'List ten main tables', handles, None, 8000, 2500, '',
                                        {'requested_count': 10}, visible)
    assert set(visible) == set(handles)
    assert all(f'[{h}] id: {p.id}' in messages[-1]['content'] and visible[h] in messages[-1]['content']
               for h, p in handles.items())
    assert '8 bullets' not in messages[0]['content']


def test_coverage_exposes_shortfall_and_missing_entries_separately():
    discovery = {'requested_count': 10, 'available_assets': 4,
                 'selected_assets': [{'symbol': f'raw.table_{n:02d}'} for n in range(4)]}
    answer = ' '.join(f'`raw.table_{n:02d}`' for n in range(4))
    coverage = check_coverage(answer, discovery)
    assert coverage['status'] == 'partial' and not coverage['missing_assets'] and coverage['covered'] == 4
    assert check_coverage('`raw.table_00`', discovery)['missing_assets'] == [f'raw.table_{n:02d}' for n in range(1, 4)]


def test_production_ask_repairs_coverage_without_changing_baseline_prompt(indexed):
    settings, _ = indexed

    class Writer:
        name = 'scripted-local'
        last_call = {}

        def __init__(self):
            self.corrections = 0

        async def stream(self, messages, temperature, max_tokens):
            assert 'number of items asked for' in messages[0]['content']
            assert 'raw.table_09' in messages[-1]['content'] and max_tokens >= 2000
            yield '1. `raw.table_00` stores cartons [S1].'

        async def complete(self, messages, temperature, max_tokens):
            if 'Verifier' in messages[0]['content']:
                return '{"supported": true, "problems": []}'
            self.corrections += 1
            return '\n'.join(f'{n + 1}. `raw.table_{n:02d}` records carton quantities with identifiers [S{n + 1}].'
                             for n in range(10))

    writer = Writer()
    runtime = build_runtime(settings, reranker=None, llm=writer)
    store = PassageStore([asset(n) for n in range(10)])
    runtime.store = store
    runtime.answers.retriever = HybridRetriever(store, BM25Index(store.passages), None, None, None,
                                                RetrievalConfig(default_mode='bm25'))
    assert runtime.answers.template.id == 'answer_c0'
    with TestClient(create_app(runtime)) as client:
        response = client.post('/api/chat', json={'query': 'List 10 main tables', 'systems': ['shop'], 'mode': 'bm25'})
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
    done = events[-1]
    assert done['prompt'] == 'answer_assistant@v4' and done['coverage']['status'] == 'complete'
    assert done['coverage']['covered'] == 10 and done['citations']['valid'] and writer.corrections == 1


def test_diagram_focus_respects_system_and_never_invents_assets(indexed):
    from eai.answer.architecture import diagram_target

    settings, _ = indexed
    runtime = build_runtime(settings, reranker=None, llm=None)
    nodes = runtime.graph.graph
    target = next((nid, n) for nid, n in nodes.nodes(data=True) if n.get('kind') == 'table' and n.get('source') == 'shop')
    question = f'Explain {target[1]["name"]} and draw its diagram'
    assert diagram_target(runtime, question, 'shop') == target[0]
    assert diagram_target(runtime, 'Can you generate one?', 'shop', [question]) == target[0]
    assert diagram_target(runtime, question, 'docs') is None
    assert diagram_target(runtime, 'Draw a diagram for unknown_table_2026', 'shop') is None
    runtime.close()


def test_named_table_facts_use_the_dictionary_and_ddl_keys():
    table = asset(0).model_copy(update={'symbol': 'logistics.raw.shipment_lines', 'text':
        'SQL TABLE raw.shipment_lines\nForeign keys: shipment_id -> raw.shipments(id)\n\n'
        'CREATE TABLE raw.shipment_lines (line_id INT PRIMARY KEY, shipment_id INT NOT NULL REFERENCES raw.shipments(id));'})
    dictionary = table.model_copy(update={'id': 'catalogue', 'kind': 'asset_dictionary', 'layer': 'doc',
        'symbol': 'raw.shipment_lines', 'text': 'Declared SQL table raw.shipment_lines\nRow grain: One shipment line.'})
    handles = {'S1': table, 'S2': dictionary}
    answer = render_grain('What is the row grain of raw.shipment_lines? Can one shipment appear in multiple rows?', handles)
    assert answer and 'one shipment line' in answer and 'Multiple rows can share the same `shipment_id`' in answer
    assert 'its primary key' in answer and '`line_id`' in answer and '[S1]' in answer and '[S2]' in answer
    fk_answer = render_foreign_keys('What are the foreign keys of raw.shipment_lines?', handles)
    assert fk_answer and '`shipment_id` references `raw.shipments(id)` [S1]' in fk_answer
    unique = table.model_copy(update={'text': table.text.replace('shipment_id INT NOT NULL', 'shipment_id INT UNIQUE NOT NULL')})
    assert render_grain('What is the row grain of raw.shipment_lines? Can one shipment appear in multiple rows?',
                        {**handles, 'S1': unique}) is None
    unclosed = table.model_copy(update={'text': table.text.replace('INT NOT NULL', "INT DEFAULT 'x")})
    assert render_grain('What is the row grain of raw.shipment_lines? Can one shipment appear in multiple rows?',
                        {**handles, 'S1': unclosed}) is None


def test_documented_bi_storage_does_not_claim_live_refresh():
    guide = asset(0).model_copy(update={'layer': 'doc', 'kind': 'section', 'language': 'markdown', 'text':
        'DOC Logistics notes\n\nThe embedded snapshot needs no database to read the rows. '
        'The Power Query partitions hold the sample bytes.'})
    scope = {'systems': ['logistics']}
    answer = render_bi_storage('Do these Power BI reports need a server to refresh the embedded rows?', {'S1': guide}, scope)
    assert answer and 'needs no database' in answer and 'Power Query partitions' in answer and answer.count('[S1]') == 2
    assert render_bi_storage('How can I configure live SQL Server refresh in Power BI?', {'S1': guide}, scope) is None


def test_recorded_totals_match_metric_names_and_do_not_substitute_missing_values():
    p = asset(0).model_copy(update={'layer': 'doc', 'kind': 'validation_snapshot',
        'symbol': 'billing.validation.json > reference_totals',
        'text': 'gross_billed_usd: "54.30"\ncompleted_net_sales_usd: 10.0\ncredits_issued_usd: "3.20"'})
    scope = {'systems': ['logistics']}
    question = 'What were total gross billed and total credits issued in the full billing snapshot?'
    answer = render_snapshot_totals(question, {'S1': p}, scope)
    assert answer and '$54.30 USD' in answer and '$3.20 USD' in answer and '$10.00' not in answer
    missing = p.model_copy(update={'text': p.text.rsplit('\n', 1)[0]})
    assert render_snapshot_totals(question, {'S1': missing}, scope) is None
