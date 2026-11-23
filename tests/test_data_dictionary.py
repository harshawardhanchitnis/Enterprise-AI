import json

import pytest

from eai.connectors import FileContext, connector_for
from eai.connectors.data_dictionary import (
    DataDictionaryConnector,
    ValidationArtifactConnector,
    link_dictionary,
)
from eai.models import Node


def test_dictionary_groups_grain_columns_foreign_keys_and_physical_names():
    text = '''layer,area,SQL Server name,SQLite name,row grain,column,SQL type,foreign key
Warehouse,Logistics,dw.shipments,dw_shipments,One shipment header.,shipment_id,BIGINT,
Warehouse,Logistics,dw.shipments,dw_shipments,One shipment header.,depot_code,VARCHAR(20),raw.depot.code
Reporting,Logistics,bi.v_dispatch,bi_v_dispatch,One depot per day.,cartons,INT,
'''
    result = connector_for('Data Dictionary.csv').parse(FileContext(source='dictionary', path='Data Dictionary.csv', text=text))
    assert len(result.passages) == 2 and len(result.facts) == 2
    first = result.passages[0]
    assert first.symbol == 'dw.shipments' and (first.start_line, first.end_line) == (2, 3)
    assert all(word in first.text for word in ('SQL table', 'One shipment header.', 'dw_shipments', 'raw.depot.code'))
    assert result.nodes[1].props['declared_kind'] == 'view' and 'SQL view' in result.passages[1].text
    assert not any(node.layer == 'data' for node in result.nodes)


def test_dictionary_tracks_multiline_cells_and_explicit_snapshot_claims():
    text = '''logical name,column name,data type,grain,description,snapshot row count
raw.depot,code,TEXT,One depot,"First description line.
Second description line.",2
'''
    result = DataDictionaryConnector().parse(FileContext(source='dictionary', path='dictionary.csv', text=text))
    p = result.passages[0]
    assert p.start_line == 2 and p.end_line == 3
    assert 'Second description line.' in p.text
    assert 'snapshot row count (not a live query): 2' in p.text


def test_large_plain_data_csv_and_unknown_json_are_ignored():
    result = DataDictionaryConnector().parse(FileContext(source='rows', path='shipment.csv',
        text='shipment_id,cartons\n' + '1,22\n' * 1_700_000))
    assert not result.passages
    result = ValidationArtifactConnector().parse(FileContext(source='metadata', path='Validation.json', text='{"customers":[1,2]}'))
    assert not result.passages
    result = ValidationArtifactConnector().parse(FileContext(source='metadata', path='invalidation.json', text='{"source_rows": 3}'))
    assert not result.passages


def test_declared_metadata_rows_have_a_bounded_parse(monkeypatch):
    import eai.connectors.data_dictionary as dictionaries

    monkeypatch.setattr(dictionaries, 'MAX_ROWS', 1)
    with pytest.raises(ValueError, match='row documentation limit'):
        dictionaries.DataDictionaryConnector().parse(FileContext(source='dictionary', path='dict.csv',
            text='table,column,type\na,x,int\na,y,int\n'))


def test_measure_dictionary_preserves_business_definition_and_dax():
    text = '''Model table,Measure,DAX,Description,Primary reporting view
Dispatch,Cartons,SUM(Dispatch[cartons]),Total shipped cartons.,bi.v_dispatch
'''
    result = DataDictionaryConnector().parse(FileContext(source='metrics', path='Measure Dictionary.csv', text=text))
    assert len(result.passages) == 1
    assert result.passages[0].symbol == 'Dispatch[Cartons]'
    assert result.passages[0].start_line == result.passages[0].end_line == 2
    assert all(s in result.passages[0].text for s in ('SUM(Dispatch[cartons])', 'Total shipped cartons.', 'bi.v_dispatch'))
    assert result.facts[0]['asset'] == 'bi.v_dispatch'


def test_validation_artifact_quotes_snapshot_status_and_preserves_limits():
    text = json.dumps({'recorded_at': '2026-01-12', 'object_counts': {f'raw.asset{i}': i for i in range(30)},
                       'sqlite_checks': {'integrity': True},
                       'power_bi_checks': {'desktop_open_and_refresh': 'not executed'}}, indent=2)
    result = connector_for('checks.validation.json').parse(FileContext(source='checks', path='checks.validation.json', text=text))
    passages = result.passages
    assert len(passages) == 5 and len({p.id for p in passages}) == 5
    assert all('not rerun when the estate was indexed' in p.text and '2026-01-12' in p.text for p in passages)
    assert any('not executed' in p.text for p in passages)
    lines = text.splitlines()
    counts = [p for p in passages if p.symbol.endswith('object_counts')]
    assert len(counts) == 2 and counts[0].end_line <= len(lines)
    assert 'raw.asset29' in '\n'.join(p.text for p in counts)


def test_dictionary_links_only_unique_scoped_sql_assets():
    ctx = FileContext(source='dictionary', path='dictionary.csv',
                      text='table,column,type\nraw.depot,code,TEXT\n')
    result = DataDictionaryConnector().parse(ctx)
    same = Node(id='data:table:logistics.raw.depot', name='logistics.raw.depot', layer='data', kind='table', source='dispatch')
    other = Node(id='data:table:commerce.raw.depot', name='commerce.raw.depot', layer='data', kind='table', source='commerce')
    nodes = {n.id: n for n in [*result.nodes, same, other]}
    kept = []
    link_dictionary(result.facts, nodes, lambda edge, target: kept.append(edge),
                    {'dictionary': 'logistics', 'dispatch': 'logistics', 'commerce': 'commerce'})
    assert len(kept) == 1 and kept[0].dst == same.id and kept[0].confidence == 'verified'
    assert kept[0].props['declaration'] and kept[0].props['documentation']
    kept.clear()
    link_dictionary(result.facts, nodes, lambda edge, target: kept.append(edge))
    assert not kept  # no system metadata: ambiguous suffixes remain unlinked
