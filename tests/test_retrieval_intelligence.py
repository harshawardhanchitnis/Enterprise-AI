from eai.config import RetrievalConfig
from eai.graph.store import GraphStore
from eai.models import Edge, Node, Passage
from eai.retrieval.discovery import analyze_question
from eai.retrieval.hybrid import HybridRetriever
from eai.retrieval.stores import BM25Index, PassageStore


def passage(symbol, *, source='logistics', layer='data', kind='table', text=None, node_id=None):
    return Passage(id=f'{source}/{layer}/{kind}/{symbol}', source=source, path='schema.sql' if layer == 'data' else 'catalog.csv',
                   layer=layer, language='sql' if layer == 'data' else 'text', kind=kind, symbol=symbol,
                   start_line=1, end_line=3, node_id=node_id,
                   text=text or f'{kind.upper()} {symbol}\nColumns: id INT, depot_code TEXT, cartons INT')


def retriever(passages):
    store = PassageStore(passages)
    return HybridRetriever(store, BM25Index(passages), None, None, None,
                           RetrievalConfig(top_k=3, default_mode='bm25', query_rewrite=False))


def test_inventory_exceeds_default_chunk_count_and_excludes_bi_and_views():
    tables = [passage(f'logistics.dw.asset_{n:02d}') for n in range(14)]
    data = [passage('Dispatch/Shipments', layer='bi'), passage('logistics.bi.shipment_summary', kind='view'), *tables]
    engine = retriever(data)
    before = engine.search('Provide me 10 main tables and explain why they matter', top_k=3)
    result = engine.search_evidence('Provide me 10 main tables and explain why they matter')
    assert len(result.discovery['selected_assets']) == 10
    assert result.discovery['requested_count'] == 10 and result.discovery['available_assets'] == 14
    assert not result.discovery['coverage_limited'] and result.discovery['catalog_subset']
    assert all(h.passage.layer == 'data' and h.passage.kind == 'table' for h in result.hits)
    assert len({h.passage.symbol for h in result.hits}) == 10
    # Evaluation baseline never opts into discovery or changes its returned top-k contract.
    after = engine.search('Provide me 10 main tables and explain why they matter', top_k=3)
    assert before == after and before.discovery is None and len(before.hits) <= 3


def test_count_of_foreign_key_targets_is_not_a_general_inventory():
    result = analyze_question('What does raw.allocations store, and which two tables do its foreign keys point to?')
    assert result.intent == 'focused'


def test_dictionary_enrichment_preserves_asset_count_and_definition_evidence():
    tables = [passage(f'logistics.dw.load_{n:02d}') for n in range(12)]
    dictionaries = [passage(f'dw.load_{n:02d}', layer='doc', kind='asset_dictionary',
                            text=f'Declared SQL table dw.load_{n:02d}. Grain: one row per shipment.') for n in range(12)]
    result = retriever(tables + dictionaries).search_evidence('Explain the ten main tables')
    assets = result.discovery['selected_assets']
    assert len(assets) == 10 and result.discovery['returned_assets'] == 10
    assert all(h.passage.kind == 'asset_dictionary' for h in result.hits[:10])
    assert all(len(a['evidence_ids']) == 2 for a in assets)
    assert all(pid in {h.passage.id for h in result.hits} for a in assets for pid in a['evidence_ids'])


def test_all_systems_never_enriches_a_sql_definition_with_another_estates_dictionary():
    definition = passage('dispatch.raw.shipments', source='dispatch-sql')
    dictionary = passage('raw.shipments', source='retail-docs', layer='doc', kind='asset_dictionary',
                         text='Declared SQL table raw.shipments. Row grain: one retail parcel.')
    engine = retriever([definition, dictionary])
    engine.system_of_source = {'dispatch-sql': 'dispatch', 'retail-docs': 'retail'}
    result = engine.search_evidence('List two SQL tables')
    assets = {asset['source']: asset for asset in result.discovery['selected_assets']}
    assert assets['dispatch-sql']['evidence_ids'] == [definition.id]
    assert assets['retail-docs']['declared_only'] and assets['retail-docs']['evidence_ids'] == [dictionary.id]


def test_metadata_targeting_disambiguates_qualified_objects_and_keeps_requested_scope():
    wanted = passage('logistics.raw.shipments', text='A record of dispatched cartons.')
    wrong_schema = passage('logistics.archive.shipments', text='Explain shipments explain shipments')
    wrong_system = passage('retail.raw.shipments', source='retail', text='Explain shipments')
    engine = retriever([wanted, wrong_schema, wrong_system])
    result = engine.search_evidence('Explain raw.shipments', top_k=1, sources={'logistics'})
    assert result.hits[0].passage.id == wanted.id
    assert result.discovery['matched_assets'] == ['logistics.raw.shipments']
    assert all(h.passage.source == 'logistics' for h in result.hits)
    assert not engine.search_evidence('List 10 main tables', sources=set()).hits


def test_semantic_tables_and_reports_are_distinct_inventory_types():
    passages = [passage('logistics.raw.shipments'), passage('Dispatch/Shipments', layer='bi'),
                passage('Dispatch/Depots', layer='bi'), passage('Dispatch dashboard', layer='bi', kind='report')]
    engine = retriever(passages)
    semantic = engine.search_evidence('List two semantic model tables')
    assert {a['symbol'] for a in semantic.discovery['selected_assets']} == {'Dispatch/Shipments', 'Dispatch/Depots'}
    reports = engine.search_evidence('List all reports')
    assert [a['symbol'] for a in reports.discovery['selected_assets']] == ['Dispatch dashboard']
    assert reports.discovery['available_assets'] == 1


def test_graph_reverse_report_lookup_finds_consumer_evidence(tmp_path):
    table = passage('logistics.raw.shipments', node_id='data:table:logistics.raw.shipments')
    view = passage('logistics.bi.shipment_summary', kind='view', node_id='data:view:logistics.bi.shipment_summary')
    report = passage('Dispatch dashboard', layer='bi', kind='report', node_id='bi:report:Dispatch')
    other = passage('Retail dashboard', source='retail', layer='bi', kind='report', node_id='bi:report:Retail')
    graph = GraphStore(f'sqlite:///{tmp_path / "graph.db"}')
    graph.replace_all([Node(id=p.node_id, name=p.symbol, layer=p.layer, kind=p.kind, source=p.source,
                            passage_id=p.id) for p in [table, view, report, other]],
                      [Edge(src=view.node_id, dst=table.node_id, type='reads', evidence=view.id),
                       Edge(src=report.node_id, dst=view.node_id, type='uses', evidence=report.id),
                       Edge(src=other.node_id, dst=table.node_id, type='uses', evidence=other.id)])
    result = retriever([table, view, report, other]).search_evidence(
        'Which report uses raw.shipments?', sources={'logistics'}, graph=graph)
    assert report.id in {h.passage.id for h in result.hits}
    assert other.id not in {h.passage.id for h in result.hits}
    assert any('graph_relationship' in h.ranks for h in result.hits if h.passage.id == report.id)


def test_main_table_ranking_favors_direct_bi_inputs_over_distant_lookup_inputs(tmp_path):
    raw = passage('logistics.raw.shipments', node_id='data:table:raw')
    fact = passage('logistics.dw.shipments', node_id='data:table:dw')
    report = passage('Dispatch dashboard', layer='bi', kind='report', node_id='bi:report:Dispatch')
    job = passage('Load dispatch', layer='etl', kind='package', node_id='etl:package:load')
    graph = GraphStore(f'sqlite:///{tmp_path / "main-graph.db"}')
    graph.replace_all([Node(id=p.node_id, name=p.symbol, layer=p.layer, kind=p.kind, source=p.source,
                            passage_id=p.id) for p in [raw, fact, report, job]],
                      [Edge(src=job.node_id, dst=raw.node_id, type='reads', evidence=job.id),
                       Edge(src=job.node_id, dst=fact.node_id, type='writes', evidence=job.id),
                       Edge(src=report.node_id, dst=fact.node_id, type='uses', evidence=report.id)])
    result = retriever([raw, fact, report, job]).search_evidence('List one main table', graph=graph)
    assert result.discovery['selected_assets'][0]['symbol'] == fact.symbol
    assert result.discovery['selected_assets'][0]['bi_distance'] == 1


def test_broad_question_has_layer_coverage_and_exposes_limits():
    passages = [passage(f'logistics.raw.load_{n}') for n in range(4)] + [
        passage('Dispatch/Shipments', layer='bi'), passage('Dispatch runbook', layer='doc', kind='section'),
        passage('LoadShipments', layer='etl', kind='package'), passage('load_shipments', layer='code', kind='python_function')]
    engine = retriever(passages)
    overview = engine.search_evidence('Explain the complete logistics dataset')
    assert {'data', 'bi', 'doc', 'etl', 'code'} <= {h.passage.layer for h in overview.hits}
    short = engine.search_evidence('List ten main tables')
    assert short.discovery['requested_count'] == 10 and short.discovery['returned_assets'] == 4
    assert short.discovery['available_assets'] == 4
    assert short.discovery['coverage_limited']
    huge = analyze_question('List 100 tables')
    assert huge.count == 100


def test_all_inventory_uses_available_assets_up_to_explicit_safety_limit():
    engine = retriever([passage(f'logistics.raw.load_{n:02d}') for n in range(45)])
    all_tables = engine.search_evidence('List all tables')
    assert all_tables.discovery['returned_assets'] == 40
    assert all_tables.discovery['requested_all'] and all_tables.discovery['coverage_limited']
    fewer = retriever(engine.store.passages[:16]).search_evidence('List every table')
    assert fewer.discovery['returned_assets'] == 16
    assert not fewer.discovery['coverage_limited']


def test_report_definition_survives_a_large_number_of_report_pages():
    definition = passage('Dispatch dashboard', layer='bi', kind='report')
    pages = [passage(f'Dispatch dashboard > Page {n}', layer='bi', kind='report_page') for n in range(20)]
    result = retriever(pages + [definition]).search_evidence('Explain Dispatch dashboard.')
    assert result.hits[0].passage == definition


def test_identical_object_names_from_different_sources_are_not_silently_merged():
    first = passage('raw.shipments', source='dispatch')
    second = passage('raw.shipments', source='retail')
    dictionary = passage('raw.shipments', source='docs', layer='doc', kind='asset_dictionary',
                         text='Declared SQL table raw.shipments. Grain: one row per shipment.')
    engine = retriever([first, second, dictionary])
    inventory = engine.search_evidence('List two main tables')
    assert len(inventory.discovery['selected_assets']) == 2
    assert {a['source'] for a in inventory.discovery['selected_assets']} == {'dispatch', 'retail'}
    assert all(len(a['evidence_ids']) == 1 for a in inventory.discovery['selected_assets'])
    named = engine.search_evidence('Explain raw.shipments')
    assert 'raw.shipments' in named.discovery['ambiguous_names']
    assert {p['source'] for p in named.discovery['matched_candidates']} == {'dispatch', 'retail'}


def test_focused_definition_includes_grain_and_measure_business_metadata():
    table = passage('logistics.raw.shipments')
    dictionary = passage('raw.shipments', layer='doc', kind='asset_dictionary', text='Grain: one row per dispatched package.')
    measure = passage('Dispatch/Shipments[Cartons Total]', layer='bi', kind='measure', text='SUM(Shipments[cartons])')
    metric = passage('Shipments[Cartons Total]', layer='doc', kind='metric_dictionary', text='Total dispatched cartons, not shipment count.')
    engine = retriever([table, dictionary, measure, metric])
    table_answer = engine.search_evidence('Explain logistics.raw.shipments.')
    assert dictionary.id in {h.passage.id for h in table_answer.hits}
    metric_answer = engine.search_evidence('Explain the Cartons Total measure.')
    assert measure.id in {h.passage.id for h in metric_answer.hits}
    assert metric.id in {h.passage.id for h in metric_answer.hits}


def test_dictionary_only_dataset_enumerates_declared_tables_without_inventing_ddl():
    first = passage('raw.shipments', layer='doc', kind='asset_dictionary',
                    text='Declared SQL table `raw.shipments` — asset dictionary documentation.\nGrain: one package.')
    second_part = first.model_copy(update={'id': first.id + '/part2', 'text': first.text + '\nColumn: depot_code TEXT'})
    view = passage('bi.shipment_totals', layer='doc', kind='asset_dictionary',
                   text='Declared SQL view `bi.shipment_totals` — asset dictionary documentation.')
    fake = passage('Something', layer='doc', kind='section', text='Declared SQL table Something')
    engine = retriever([first, second_part, view, fake])
    tables = engine.search_evidence('List all tables', sources={'logistics'})
    assert tables.discovery['available_assets'] == tables.discovery['returned_assets'] == 1
    asset = tables.discovery['selected_assets'][0]
    assert asset['symbol'] == 'raw.shipments' and asset['kind'] == 'table' and asset['declared_only']
    assert len(asset['evidence_ids']) == 2
    assert all(h.passage.layer == 'doc' for h in tables.hits)
    assert 'without a parsed SQL definition' in tables.discovery['selection_basis']
    views = engine.search_evidence('List all views')
    assert [a['symbol'] for a in views.discovery['selected_assets']] == ['bi.shipment_totals']


def test_dictionary_type_cannot_override_a_parsed_sql_view():
    view = passage('logistics.bi.shipment_totals', kind='view')
    declaration = passage('bi.shipment_totals', layer='doc', kind='asset_dictionary',
                          text='Declared SQL table `bi.shipment_totals` — asset dictionary documentation.')
    result = retriever([view, declaration]).search_evidence('List all tables')
    assert result.discovery['selected_assets'] == []


def test_requested_count_recognition_does_not_enumerate_report_dependencies():
    assert analyze_question('Give me twelve most important SQL tables').count == 12
    assert analyze_question('Show me one table').count == 1
    assert analyze_question('Which tables does the Dispatch report use?').intent == 'focused'
    assert analyze_question('Explain a table called raw.shipments').intent == 'focused'
    assert analyze_question('List five main warehouse tables and explain their uses').count == 5


def test_inventory_adds_edge_statement_join_and_quality_evidence_without_other_load(tmp_path):
    table = passage('logistics.dw.shipments', node_id='data:table:shipments')
    load = passage('Shipment replay load', kind='insert', text='INSERT INTO dw.shipments SELECT * FROM raw.shipments;',
                   node_id='data:script:loads')
    other_load = passage('Alert load', kind='insert', text='INSERT INTO dw.alerts SELECT * FROM raw.alerts;',
                         node_id='data:script:loads')
    view = passage('logistics.bi.dispatch_summary', kind='view', node_id='data:view:summary',
                   text='CREATE VIEW bi.dispatch_summary AS SELECT s.cartons, d.title FROM dw.shipments s JOIN dw.depot d ON s.depot_code=d.code;')
    check = passage('Manifest expected versus actual', layer='etl', kind='quality_check', node_id='etl:quality_check:manifest',
                    text='Expected result 0. SELECT COUNT(*) FROM dw.shipments WHERE expected_cartons<>actual_cartons;')
    graph = GraphStore(f'sqlite:///{tmp_path / "inventory-graph.db"}')
    nodes = [Node(id=p.node_id, name=p.symbol, layer=p.layer, kind=p.kind, source=p.source, passage_id=p.id)
             for p in [table, view, check]]
    nodes += [Node(id='data:script:loads', name='loads.sql', layer='data', kind='script', source='logistics',
                   passage_id=other_load.id),
              Node(id='data:table:raw', name='raw.shipments', layer='data', kind='table', source='logistics'),
              Node(id='data:table:alerts', name='dw.alerts', layer='data', kind='table', source='logistics'),
              Node(id='data:table:raw_alerts', name='raw.alerts', layer='data', kind='table', source='logistics')]
    graph.replace_all(nodes, [Edge(src=load.node_id, dst=table.node_id, type='writes', evidence=load.id),
                              Edge(src=load.node_id, dst='data:table:raw', type='reads', evidence=load.id),
                              Edge(src=load.node_id, dst='data:table:alerts', type='writes', evidence=other_load.id),
                              Edge(src=load.node_id, dst='data:table:raw_alerts', type='reads', evidence=other_load.id),
                              Edge(src=view.node_id, dst=table.node_id, type='reads', evidence=view.id),
                              Edge(src=check.node_id, dst=table.node_id, type='checks', evidence=check.id)])
    result = retriever([table, load, other_load, view, check]).search_evidence('List one main table', graph=graph)
    ids = {h.passage.id for h in result.hits}
    assert {table.id, load.id, view.id, check.id} <= ids and other_load.id not in ids
    assert result.hits[0].passage.id == table.id
    assert {load.id, view.id, check.id} <= set(result.discovery['selected_assets'][0]['evidence_ids'])


def test_inventory_canonicalizes_local_report_and_model_definitions(tmp_path):
    report1 = passage('Dispatch Operations', layer='bi', kind='workspace_report', node_id='bi:workspace_report:r1')
    report2 = passage('Dispatch Finance', layer='bi', kind='workspace_report', node_id='bi:workspace_report:r2')
    local1 = passage('Dispatch.Operations.Report', layer='bi', kind='report', node_id='bi:report:local1')
    local2 = passage('Dispatch.Finance.Report', layer='bi', kind='report', node_id='bi:report:local2')
    shared = passage('Dispatch Shared Model', layer='bi', kind='shared_model', node_id='bi:shared_model:m1')
    model = passage('Dispatch.SemanticModel', layer='bi', kind='model', node_id='bi:model:local')
    extra = passage('Unpublished Export', layer='bi', kind='report', node_id='bi:report:extra')
    graph = GraphStore(f'sqlite:///{tmp_path / "canonical-graph.db"}')
    passages = [report1, report2, local1, local2, shared, model, extra]
    graph.replace_all([Node(id=p.node_id, name=p.symbol, layer=p.layer, kind=p.kind, source=p.source,
                            passage_id=p.id) for p in passages],
                      [Edge(src=report1.node_id, dst=local1.node_id, type='using_definition', evidence=report1.id),
                       Edge(src=report2.node_id, dst=local2.node_id, type='using_definition', evidence=report2.id),
                       Edge(src=shared.node_id, dst=model.node_id, type='using_definition', evidence=shared.id)])
    engine = retriever(passages)
    reports = engine.search_evidence('List all reports', graph=graph)
    assert reports.discovery['returned_assets'] == reports.discovery['available_assets'] == 3
    assert {a['symbol'] for a in reports.discovery['selected_assets']} == {report1.symbol, report2.symbol, extra.symbol}
    assert local1.id in next(a['evidence_ids'] for a in reports.discovery['selected_assets'] if a['symbol'] == report1.symbol)
    models = engine.search_evidence('List all models', graph=graph)
    assert models.discovery['returned_assets'] == 1 and models.discovery['selected_assets'][0]['symbol'] == shared.symbol
    assert models.discovery['selected_assets'][0]['definition_aliases'] == [model.symbol]


def test_two_workspace_instances_reusing_one_local_definition_stay_distinct(tmp_path):
    first = passage('Dispatch Primary', layer='bi', kind='workspace_report', node_id='bi:workspace_report:a')
    second = passage('Dispatch Test', layer='bi', kind='workspace_report', node_id='bi:workspace_report:b')
    local = passage('Dispatch.Report', layer='bi', kind='report', node_id='bi:report:local')
    graph = GraphStore(f'sqlite:///{tmp_path / "instances-graph.db"}')
    graph.replace_all([Node(id=p.node_id, name=p.symbol, layer=p.layer, kind=p.kind, source=p.source,
                            passage_id=p.id) for p in [first, second, local]],
                      [Edge(src=p.node_id, dst=local.node_id, type='using_definition', evidence=p.id)
                       for p in [first, second]])
    result = retriever([first, second, local]).search_evidence('List all reports', graph=graph)
    assert result.discovery['returned_assets'] == 2
    assert {a['symbol'] for a in result.discovery['selected_assets']} == {first.symbol, second.symbol}


def guide_section(title, body, source='logistics-guide'):
    return Passage(id=f'{source}/guide/{title}', source=source, path='guide.md', layer='doc', language='markdown',
                   kind='section', symbol=f'Logistics onboarding guide (draft) > {title}', start_line=1, end_line=9,
                   text=f'DOC guide.md: {title}\n\n{body}')


def test_convention_question_puts_the_curated_guide_first():
    tables = [passage(f'logistics.dw.depot_{n:02d}', text=f'TABLE depot_{n:02d}\nColumns: id INT, cartons INT, cents INT')
              for n in range(12)]
    money = guide_section('Money is stored in cents', 'Warehouse amounts are integer cents; divide by 100 before comparing.')
    other = guide_section('Who to ask', 'No owner is recorded.')
    engine = retriever([*tables, money, other])
    engine.system_of_source = {'logistics': 'logistics', 'logistics-guide': 'logistics'}
    result = engine.search_evidence('Why does my warehouse total not match the report? Is it stored in cents?')
    assert result.hits[0].passage.id == money.id and 'guide' in result.hits[0].ranks
    # A question about one object, with no convention words, is left to the ordinary ranking.
    plain = engine.search_evidence('Explain logistics.dw.depot_03')
    assert 'guide' not in plain.hits[0].ranks


def test_guide_traps_join_the_metric_rules_for_a_named_view():
    view = passage('logistics.bi.v_shipments', kind='view', text='VIEW bi.v_shipments\nColumns: shipment_id INT, status TEXT, cartons INT')
    traps = guide_section('Traps that change the answer', 'bi.v_shipments holds every status; filter status for shipped cartons.')
    engine = retriever([view, traps])
    engine.system_of_source = {'logistics': 'logistics', 'logistics-guide': 'logistics'}
    result = engine.search_evidence('How many cartons are in bi.v_shipments?')
    assert any(h.passage.id == traps.id and 'metric_rules' in h.ranks for h in result.hits)


def test_guides_of_other_systems_stay_out_of_an_unscoped_answer():
    tables = [passage(f'logistics.dw.depot_{n:02d}') for n in range(6)]
    foreign = guide_section('Naming conventions', 'Retail prefixes every table with rt_ and stores cents.', source='retail-guide')
    engine = retriever([*tables, foreign])
    engine.system_of_source = {'logistics': 'logistics', 'retail-guide': 'retail'}
    result = engine.search_evidence('What naming conventions do the depot tables follow?')
    assert all('guide' not in h.ranks for h in result.hits)


def test_a_transformation_question_puts_the_statement_that_loads_the_table_first():
    """'How is X cleaned?' is answered by the statement that writes X, not by a truncate step or a profile."""
    from types import SimpleNamespace

    import networkx as nx

    from eai.models import Passage
    from eai.retrieval.discovery import _TRANSFORM, _writers

    def passage(pid, kind, text, start=1, end=5):
        return Passage(id=pid, source="dwh", path=f"{pid}.sql", layer="data" if kind == "table" else "etl",
                       language="sql", kind=kind, symbol=pid, start_line=start, end_line=end, text=text,
                       node_id=f"n:{pid}")

    table = passage("silver.customers", "table", "CREATE TABLE silver.customers (gender NVARCHAR(10))")
    truncate = passage("truncate", "sql_task", "TRUNCATE TABLE silver.customers", 1, 2)
    load = passage("load_silver", "procedure", "INSERT INTO silver.customers SELECT CASE WHEN g = 'F' THEN 'Female' END", 1, 40)
    flow = passage("flow", "data_flow", "SSIS DATA FLOW 'Load customers'", 1, 90)
    g = nx.DiGraph()
    for p in (table, truncate, load, flow):
        g.add_node(p.node_id, source="dwh")
    for p in (truncate, load, flow):
        g.add_edge(p.node_id, table.node_id, type="writes", evidence=p.id)
    by_id = {p.id: p for p in (table, truncate, load, flow)}
    assert _writers(table, SimpleNamespace(graph=g), by_id, None) == ["load_silver", "flow"]
    assert _writers(table, SimpleNamespace(graph=g), by_id, {"other"}) == []  # another system's writers are not used
    assert _TRANSFORM.search("How is the customer gender cleaned when it is loaded?")
    assert not _TRANSFORM.search("What columns does silver.customers have?")
