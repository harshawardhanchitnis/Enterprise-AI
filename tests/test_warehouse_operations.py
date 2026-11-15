"""Warehouse contracts tested with independently chosen rows and deliberately corrupted data."""

import asyncio
import sqlite3
from dataclasses import replace
from datetime import date

import pytest

from eai.config import PROJECT_ROOT, SandboxConfig, SourceConfig
from eai.data_answers import DataAnswerService
from eai.operations import definition_list, quality_report, route_metric


@pytest.fixture
def warehouse_ops(mini_settings, tmp_path):
    path = tmp_path / 'warehouse.db'
    with sqlite3.connect(path) as c:
        c.executescript('''CREATE TABLE Fact_Sale (
            "Sale Key" INTEGER, "City Key" INTEGER, "Invoice Date Key" TEXT,
            "Total Excluding Tax" REAL, "Tax Amount" REAL, "Total Including Tax" REAL, Profit REAL);
            CREATE TABLE Dimension_City ("City Key" INTEGER, City TEXT, "State Province" TEXT);
            CREATE TABLE Dimension_Date (Date TEXT);
            INSERT INTO Fact_Sale VALUES
              (1, 10, '2014-12-31', 100, 10, 110, 40),
              (2, 20, '2015-01-01', 200, 20, 220, 80),
              (3, 20, '2015-01-02', 300, 30, 330, 120);
            INSERT INTO Dimension_City VALUES (10, 'Lake', 'Alpha'), (20, 'Hill', 'Beta');
            INSERT INTO Dimension_Date VALUES ('2014-12-31'), ('2015-01-01'), ('2015-01-02');''')
    source = SourceConfig(name='warehouse-contracts', system='wideworldimporters',
                          path=PROJECT_ROOT / 'demo-estate/wwi-operations', include=['*.operations.json', '*.md'])
    return replace(mini_settings, sources=[source], sandbox=SandboxConfig(
        system='wideworldimporters', database=path, dialect='tsql'), extra_sandboxes=[])


def test_warehouse_metrics_execute_without_model_and_keep_inclusive_dates(warehouse_ops):
    service = DataAnswerService(warehouse_ops)
    a = asyncio.run(service.ask('selected metric', 'wideworldimporters', metric='warehouse_sales_totals',
                                period_start=date(2015, 1, 1), period_end=date(2015, 1, 1)))
    assert a.status == 'verified' and a.rows == [[200.0, 20.0, 220.0, 80.0, 1]]
    assert a.calls == [] and 'Invoice Date Key' in a.sql
    b = asyncio.run(service.ask('selected metric', 'wideworldimporters', metric='warehouse_profit_by_state'))
    assert b.rows == [['Beta', 200.0], ['Alpha', 40.0]]
    c = asyncio.run(service.ask('selected metric', 'wideworldimporters', metric='warehouse_sales_coverage'))
    assert c.rows == [[3, '2014-12-31', '2015-01-02']]
    assert len(definition_list(warehouse_ops, 'wideworldimporters')) == 4


def test_quality_pack_passes_clean_data_without_inventing_job_history(warehouse_ops):
    report = quality_report(warehouse_ops, 'wideworldimporters')
    assert len(report['checks']) == 8 and all(c['status'] == 'passed' for c in report['checks'])
    assert report['runs'] == [] and report['freshness'] == []


def test_quality_pack_finds_wrong_tax_keys_missing_money_and_duplicate_grain(warehouse_ops):
    with sqlite3.connect(warehouse_ops.sandbox.database) as c:
        c.execute('UPDATE Fact_Sale SET "Total Including Tax"=999 WHERE "Sale Key"=1')
        c.execute('UPDATE Fact_Sale SET "City Key"=999, "Tax Amount"=NULL WHERE "Sale Key"=2')
        c.execute('UPDATE Fact_Sale SET "Sale Key"=1 WHERE "Sale Key"=3')
    report = {c['id']: c for c in quality_report(warehouse_ops, 'wideworldimporters')['checks']}
    for name in ['sale_key_unique', 'sale_city_reference', 'sale_money_present', 'sale_tax_reconciles']:
        assert report[name]['status'] == 'failed' and report[name]['actual'] == 1
    assert report['sale_invoice_date_reference']['status'] == 'passed'


def test_calendar_and_ranked_metric_questions_execute_without_an_llm(warehouse_ops):
    class NoModel:
        async def complete(self, *args, **kwargs):
            raise AssertionError('A supported approved metric must not need SQL generation')

    service = DataAnswerService(warehouse_ops, llm=NoModel())
    a = asyncio.run(service.ask('Which state had the highest total warehouse profit in calendar year 2015 and how much?',
                                'wideworldimporters'))
    assert a.rows == [['Beta', 200.0]] and a.calls == [] and a.metric['parameters']['limit'] == 1
    assert '2015-01-01' in a.sql and '2015-12-31' in a.sql
    b = asyncio.run(service.ask('Show the top 2 states by warehouse profit', 'wideworldimporters'))
    assert b.rows == [['Beta', 200.0], ['Alpha', 40.0]] and b.calls == []
    c = asyncio.run(service.ask('Show WideWorldImporters warehouse profit by province for 2014', 'wideworldimporters'))
    assert c.rows == [['Alpha', 40.0]] and c.calls == []


@pytest.mark.parametrize('question', [
    'Which state had the highest warehouse profit in 2015 excluding Beta?',
    'Show the top 3 states by warehouse profit over 500',
    'Show warehouse profit by state for fiscal year 2015',
    'Show warehouse profit by state between 2014 and 2015',
    'Show the lowest warehouse profit by state',
    'Show the top 300 states by warehouse profit',
    'Which state had the highest average warehouse profit?',
    'Show all states with the highest warehouse profit',
    'Was 2015 the year with the highest warehouse profit by state?',
    'Which year had the highest warehouse profit by state in 2015?',
    '2015 was the year with the highest warehouse profit by state?',
    'Which warehouse had the highest total profit by state in 2015?',
    'Show warehouse profit % by state for 2015',
    'Show warehouse profit / sale by state for 2015',
    'Show warehouse profit by state for 2015 東京',
])
def test_metric_routing_never_ignores_unsupported_filters_or_meanings(warehouse_ops, question):
    assert route_metric(warehouse_ops, question, 'wideworldimporters') is None
