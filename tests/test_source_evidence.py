"""Evidence windows and view definitions must retain facts beyond the opening excerpt."""

from eai.connectors.base import FileContext
from eai.connectors.sql import SqlConnector
from eai.source_evidence import excerpt, named_assets


def test_trailing_comment_after_a_view_keeps_window_expression_and_output_lineage():
    raw = SqlConnector().parse(FileContext(source='test', path='mart.sql', sql_dialect='tsql', database='Retail', text='''
CREATE VIEW mart.products AS
SELECT ROW_NUMBER() OVER (ORDER BY p.code) AS product_key, p.unit_cost AS cost
FROM refined.products p WHERE p.end_date IS NULL; -- current versions only
GO
'''))
    assert any(n.name == 'retail.mart.products.cost' for n in raw.nodes)
    assert any(e.src == 'data:column:retail.mart.products.cost' and e.dst == 'data:column:retail.refined.products.unit_cost'
               for e in raw.edges)


def test_source_window_reaches_late_transformation_without_making_up_text():
    source = 'Load catalog\n' + ('SELECT other_value FROM other_table;\n' * 90) + '''
INSERT INTO curated.locations
SELECT CASE WHEN region_code = 'ZZ' THEN 'Unknown Region' ELSE region_code END
FROM landed.locations;
''' + ('SELECT unrelated FROM other_table;\n' * 80)
    focused = excerpt(source, 'region_code cleaning', 700)
    assert "'ZZ'" in focused and 'Unknown Region' in focused and 'FROM landed.locations' in focused
    assert len(focused) < 900 and '[earlier source omitted]' in focused


def test_unique_named_measure_beats_related_assets_but_duplicate_names_are_ambiguous():
    from types import SimpleNamespace

    import networkx as nx

    graph = nx.DiGraph()
    graph.add_node('measure:one', name='[Revenue]', kind='measure', source='one', props={'measure': 'Revenue'})
    graph.add_node('measure:ratio', name='Model.Revenue per order', kind='measure', source='one')
    graph.add_node('measure:two', name='Another.Revenue', kind='measure', source='two')
    store = SimpleNamespace(graph=graph)
    assert named_assets(store, 'Explain Revenue and its sources', {'one'}) == ['measure:one']
    assert named_assets(store, 'Explain Revenue and its sources') == []
    graph.add_node('bi:column:place', name='Locations[Region]', kind='column', layer='bi', source='one')
    assert named_assets(store, 'Where does Region in this chart come from?', {'one'}) == ['bi:column:place']


def test_answer_definitions_come_only_from_evidence_already_retrieved():
    from types import SimpleNamespace

    import networkx as nx

    from eai.agents.supervisor import source_definitions

    graph = nx.DiGraph()
    graph.add_node('measure:revenue', name='Example.Revenue', kind='measure', source='source', passage_id='p')
    ctx = SimpleNamespace(graph=SimpleNamespace(graph=graph), use_knowledge_graph=True,
                          lookup=lambda _: SimpleNamespace(text="MEASURE Revenue\nDAX:\nSUM('Lines'[amount])"))
    state = {'question': 'Explain Revenue', 'evidence': {}}
    assert source_definitions(ctx, state, 'A paraphrase.') == 'A paraphrase.'
    state['evidence'] = {'p': {'handle': 'S1', 'kind': 'measure'}}
    written = source_definitions(ctx, state, 'Revenue sums the amount [S1].')
    assert "SUM('Lines'[amount])" in written and 'Source DAX' in written
    assert source_definitions(ctx, state, written) == written  # no duplicate definition on revision


def test_source_lineage_retains_exact_intermediate_fields_only_when_evidence_was_obtained():
    from types import SimpleNamespace

    import networkx as nx

    from eai.agents.supervisor import source_definitions

    graph = nx.DiGraph()
    graph.add_node('measure:cost', name='[Cost]', kind='measure', source='test', passage_id='measure')
    store = SimpleNamespace(graph=graph, dependencies=lambda *_: [
        {'name': 'retail.refined.products.unit_cost', 'kind': 'column', 'layer': 'data',
         'passage_id': 'field', 'confidence': 'possible'}])
    ctx = SimpleNamespace(graph=store, use_knowledge_graph=True,
                          lookup=lambda _: SimpleNamespace(text="MEASURE Cost\nDAX:\nSUM('Lines'[cost])"))
    state = {'question': 'Explain Cost lineage and its source file',
             'evidence': {'measure': {'handle': 'S1', 'kind': 'measure'}}}
    assert 'retail.refined.products.unit_cost' not in source_definitions(ctx, state, 'Cost [S1].')
    state['evidence']['field'] = {'handle': 'S2', 'kind': 'column'}
    text = source_definitions(ctx, state, 'Cost [S1].')
    assert 'retail.refined.products.unit_cost' in text and '| possible | [S2]' in text


def test_a_change_question_resolves_the_object_it_names_and_refuses_to_guess():
    from types import SimpleNamespace

    import networkx as nx

    from eai.source_evidence import change_target

    g = nx.DiGraph()
    g.add_node('data:column:owners.telephone', name='owners.telephone', kind='column', source='app')
    g.add_node('code:field:Owner.telephone', name='Owner.telephone', kind='field', source='app')
    g.add_node('bi:column:Contacts.telephone', name='Owner Contacts[telephone]', kind='column', source='bi')
    g.add_node('data:column:dw.dim.employee.is salesperson', name='dw.dimension.employee.is salesperson',
               kind='column', source='dw')
    g.add_node('data:column:dw.stage.is salesperson', name='dw.integration.employee_staging.is salesperson',
               kind='column', source='dw')
    g.add_node('data:column:a.name', name='a.name', kind='column', source='app')
    store = SimpleNamespace(graph=g)
    assert change_target(store, 'If owners.telephone were renamed, what breaks?') == 'data:column:owners.telephone'
    assert change_target(store, 'What breaks if the [Is Salesperson] column of Dimension.Employee is renamed?') \
        == 'data:column:dw.dim.employee.is salesperson'
    assert change_target(store, 'What if the name changes?') is None  # an everyday word names nothing


def test_seed_adds_a_called_method_and_a_templates_getter_named_by_the_question():
    from types import SimpleNamespace

    import networkx as nx

    from eai.agents.graph import _callee_passages
    from eai.agents.toolbox import Evidence

    g = nx.DiGraph()
    g.add_node('code:method:a.Owner.addPet', kind='method', name='Owner.addPet', passage_id='p-add')
    g.add_node('code:method:a.Base.isNew', kind='method', name='Base.isNew', passage_id='p-new')
    g.add_node('code:method:a.Base.getId', kind='method', name='Base.getId', passage_id='p-id')
    g.add_edge('code:method:a.Owner.addPet', 'code:method:a.Base.isNew', type='calls')
    g.add_edge('code:method:a.Owner.addPet', 'code:method:a.Base.getId', type='calls')
    g.add_node('code:template:vets.html', kind='template', name='vets.html')
    g.add_node('code:field:a.Vet.specialties', kind='field', name='Vet.specialties', passage_id='p-field')
    g.add_node('code:method:a.Vet.getSpecialties', kind='method', name='Vet.getSpecialties', passage_id='p-get')
    g.add_edge('code:template:vets.html', 'code:field:a.Vet.specialties', type='uses')
    passages = {pid: SimpleNamespace(id=pid, symbol=pid, layer='code', kind='method', path='x.java', start_line=1,
                                     end_line=2, source='s', text='...') for pid in ('p-add', 'p-new', 'p-id', 'p-get')}
    ctx = SimpleNamespace(graph=SimpleNamespace(graph=g), lookup=passages.get)
    seed = Evidence({}, passages.get)
    lines = _callee_passages(ctx, seed, [{'node_id': 'code:method:a.Owner.addPet', 'symbol': 'addPet'}],
                             'How does it decide a pet is new?')
    assert len(lines) == 1 and 'p-new' in lines[0] and 'p-id' not in seed.items
    seed = Evidence({}, passages.get)
    lines = _callee_passages(ctx, seed, [{'node_id': 'code:template:vets.html', 'symbol': 'vets.html'}],
                             "In what order are a vet's specialties listed?")
    assert len(lines) == 1 and 'p-get' in lines[0]
