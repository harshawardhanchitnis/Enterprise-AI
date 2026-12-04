"""Deliberately colliding surrogate/OLTP IDs: executable SQL can still mean the wrong thing."""

import json
import sqlite3

import pytest

from eai.data_answers import link_schema
from eai.query_semantics import domain, validate
from eai.sandbox import SandboxDB, SandboxError


@pytest.fixture
def warehouse(tmp_path):
    path = tmp_path / "sample.db"
    with sqlite3.connect(path) as c:
        c.executescript('''CREATE TABLE Fact_Trade ("Place Key" INT, amount INT);
            CREATE TABLE Dimension_Place ("Place Key" INT, name TEXT);
            CREATE TABLE Places (PlaceID INT, name TEXT);
            CREATE TABLE Invoices (id INT);
            INSERT INTO Fact_Trade VALUES (7, 20), (9, 30);
            INSERT INTO Dimension_Place VALUES (7, 'East'), (9, 'West');
            INSERT INTO Places VALUES (7, 'Wrong East'), (9, 'Wrong West');
            INSERT INTO Invoices VALUES (1);''')
    path.with_suffix('.json').write_text(json.dumps({'warehouse': {'qualified': {
        'fact.trade': 'Fact_Trade', 'dimension.place': 'Dimension_Place'}}}), encoding='utf-8')
    return SandboxDB(path, dialect='tsql')


KEYS = [('Fact_Trade', 'Place Key', 'Dimension_Place', 'Place Key')]


def test_warehouse_schema_omits_transactional_lookalikes_and_exposes_declared_keys(warehouse):
    linked = link_schema(warehouse, 'Warehouse trade amount by place', KEYS)
    assert set(linked.tables) == {'Fact_Trade', 'Dimension_Place'}
    assert 'fact.trade' in linked.text and 'Place Key' in linked.text and 'Invoices' not in linked.text


@pytest.mark.parametrize('sql', ['SELECT COUNT(*) FROM Invoices',
    'WITH x AS (SELECT COUNT(*) AS n FROM Invoices) SELECT n FROM x',
    'SELECT * FROM (SELECT COUNT(*) FROM Invoices) x'])
def test_wrong_dataset_is_rejected_even_when_hidden_in_a_subquery(warehouse, sql):
    with pytest.raises(SandboxError, match='warehouse data') as err:
        validate(warehouse, sql, 'How many warehouse fact rows?', KEYS)
    assert err.value.code == 'wrong_dataset'


def test_executable_cross_dataset_surrogate_join_is_rejected(warehouse):
    sql = 'SELECT p.name, SUM(t.amount) FROM Fact_Trade t JOIN Places p ON t.[Place Key]=p.PlaceID GROUP BY p.name'
    assert warehouse.select(sql).rows  # real SQLite accepts it, with wrong dimensional meaning
    with pytest.raises(SandboxError) as err:
        validate(warehouse, sql, joins=KEYS)
    assert err.value.code == 'unapproved_join'


def test_wrong_warehouse_key_and_cross_join_are_rejected(warehouse):
    for condition in ['ON f.amount = d.[Place Key]', 'ON 1=1']:
        with pytest.raises(SandboxError) as err:
            validate(warehouse, 'SELECT * FROM Fact_Trade f JOIN Dimension_Place d '+condition, joins=KEYS)
        assert err.value.code == 'unapproved_join'


def test_actual_declared_warehouse_key_works_in_either_direction(warehouse):
    for condition in ['f.[Place Key] = d.[Place Key]', 'd.[Place Key] = f.[Place Key]']:
        sql = 'SELECT d.name, SUM(f.amount) FROM Fact.Trade f JOIN Dimension.Place d ON '+condition+' GROUP BY d.name'
        checked = validate(warehouse, sql, 'warehouse trade by place', KEYS)
        assert warehouse.select(checked).rows == [['East', 20], ['West', 30]]


def test_a_negated_dataset_is_not_mistaken_for_the_requested_dataset(warehouse):
    assert domain(warehouse, 'Count warehouse fact rows, not transactional invoices') == 'warehouse'
    assert domain(warehouse, 'Count transactional invoices, not warehouse fact rows') == 'transactional'


def test_including_tax_cannot_be_relabelled_as_excluding_tax(warehouse):
    with sqlite3.connect(warehouse.database) as c:
        c.execute('ALTER TABLE Fact_Trade ADD COLUMN "Total Including Tax" REAL')
        c.execute('ALTER TABLE Fact_Trade ADD COLUMN "Total Excluding Tax" REAL')
        c.execute('ALTER TABLE Fact_Trade ADD COLUMN "Tax Amount" REAL')
    # New handle refreshes the cached schema after changing this test-only fixture.
    db = SandboxDB(warehouse.database)
    with pytest.raises(SandboxError) as err:
        validate(db, 'SELECT SUM([Total Including Tax]) AS excluding_tax FROM Fact_Trade', 'Sales excluding tax')
    assert err.value.code == 'wrong_metric'
    validate(db, 'SELECT SUM([Total Including Tax] - [Tax Amount]) FROM Fact_Trade', 'Sales excluding tax')
    validate(db, 'SELECT SUM([Total Including Tax]), SUM([Total Excluding Tax]) FROM Fact_Trade',
             'Sales including tax and excluding tax')


def test_transactional_tables_join_only_on_declared_keys(tmp_path):
    import sqlite3

    from eai.query_semantics import validate
    from eai.sandbox import SandboxDB, SandboxError

    path = tmp_path / "clinic.db"
    with sqlite3.connect(path) as c:
        c.executescript("CREATE TABLE pets (id INTEGER, name TEXT); CREATE TABLE visits (id INTEGER, pet_id INTEGER);"
                        "CREATE TABLE vets (id INTEGER, last_name TEXT);")
    db = SandboxDB(path)
    joins = [("visits", "pet_id", "pets", "id")]
    validate(db, "SELECT v.id, p.name FROM visits v JOIN pets p ON p.id = v.pet_id", "", joins)
    for bad in ("SELECT v.id, x.last_name FROM visits v, vets x",
                "SELECT v.id, p.name FROM visits v JOIN pets p ON p.id = v.id"):
        with pytest.raises(SandboxError, match="declares"):
            validate(db, bad, "", joins)
    validate(db, "SELECT v.id, x.last_name FROM visits v, vets x", "", [])  # nothing declared: not judged


def test_tie_check_skips_sql_with_an_unclosed_quote():
    from eai.query_semantics import tie_probe

    assert tie_probe("SELECT name FROM Places WHERE name = 'O'Brien' ORDER BY 1 LIMIT 1", "Which place has the most?") is None
