"""Warehouse tables copied into the WideWorldImporters sandbox beside the transactional tables.

SQL Server is replaced by a stand-in connection, so the copy, the naming and the queries are tested without
Docker. The real restore (`eai sandbox build --system wideworldimporters --warehouse`) uses the same code.
"""

import datetime as dt
import decimal
import json
import sqlite3

import pytest

from eai.sandbox import SandboxDB, SandboxError
from eai.sandbox_restore import add_warehouse_tables, warehouse_table_name

TABLES = {
    ("Fact", "Sale"): ([("Sale Key", "bigint"), ("City Key", "int"), ("Invoice Date Key", "date"),
                        ("Total Excluding Tax", "decimal")],
                       [(1, 10, dt.date(2013, 1, 1), decimal.Decimal("100.50")),
                        (2, 10, dt.date(2013, 1, 2), decimal.Decimal("49.50")),
                        (3, 20, dt.date(2016, 5, 31), decimal.Decimal("10.00"))]),
    ("Dimension", "City"): ([("City Key", "int"), ("City", "nvarchar"), ("State Province", "nvarchar")],
                            [(10, "Abbottsburg", "North Carolina"), (20, "Absecon", "New Jersey")]),
}


class _Cursor:
    def __init__(self, as_dict: bool):
        self.as_dict, self.rows = as_dict, []

    def execute(self, sql: str, params=()):
        if "sys.columns" in sql:
            sch, tbl = (p.strip("[]") for p in params[0].split("].["))
            cols = TABLES.get((sch, tbl), ([], []))[0]
            self.rows = [{"name": n, "ty": t} for n, t in cols]
        elif "COUNT_BIG" in sql:
            key = next(k for k in TABLES if f"[{k[0]}].[{k[1]}]" in sql)
            self.rows = [{"n": len(TABLES[key][1])}]
        else:
            key = next(k for k in TABLES if f"[{k[0]}].[{k[1]}]" in sql)
            self.rows = list(TABLES[key][1])

    def fetchall(self):
        rows, self.rows = self.rows, []
        return rows

    def fetchone(self):
        return self.rows[0]

    def fetchmany(self, n):
        batch, self.rows = self.rows[:n], self.rows[n:]
        return batch


class _Conn:
    def cursor(self, as_dict: bool = False):
        return _Cursor(as_dict)

    def close(self):
        pass


@pytest.fixture
def sandbox(tmp_path):
    """A transactional sandbox as the restore leaves it: tables without their schema, and its JSON."""
    path = tmp_path / "wideworldimporters.db"
    conn = sqlite3.connect(path)
    conn.execute('CREATE TABLE "Cities" ("CityID" INTEGER, "CityName" TEXT)')
    conn.execute("INSERT INTO Cities VALUES (1, 'Aaronsburg')")
    conn.commit()
    conn.close()
    path.with_suffix(".json").write_text(json.dumps({"database": "WideWorldImporters", "tables": {"Cities": 1}}),
                                         encoding="utf-8")
    return path


def test_warehouse_names_keep_their_schema():
    assert warehouse_table_name("Fact.Sale") == "Fact_Sale"
    assert warehouse_table_name("Fact.Stock Holding") == "Fact_Stock_Holding"


def test_selected_warehouse_tables_are_added_beside_the_transactional_ones(sandbox, tmp_path):
    rep = add_warehouse_tables(tmp_path / "WideWorldImportersDW-Full.bak", sandbox, "image", "WideWorldImportersDW",
                               ["Fact.Sale", "Dimension.City"], log=lambda *_: None, connect=_Conn)
    assert rep["tables"] == {"Fact_Sale": 3, "Dimension_City": 2}
    assert rep["coverage"] == {"Fact.Sale.Invoice Date Key": ["2013-01-01", "2016-05-31"]}
    meta = json.loads(sandbox.with_suffix(".json").read_text(encoding="utf-8"))
    assert meta["tables"] == {"Cities": 1}  # the transactional record is kept
    assert meta["warehouse"]["qualified"] == {"fact.sale": "Fact_Sale", "dimension.city": "Dimension_City"}
    db = SandboxDB(sandbox, dialect="tsql")
    assert {o["name"] for o in db.objects()} == {"Cities", "Fact_Sale", "Dimension_City"}
    # the transactional Cities table and the warehouse City dimension stay two tables
    assert db.select("SELECT CityName FROM Application.Cities").rows == [["Aaronsburg"]]
    by_city = db.select("""SELECT c.[City], SUM(s.[Total Excluding Tax]) AS total
                           FROM Fact.Sale AS s JOIN Dimension.City AS c ON c.[City Key] = s.[City Key]
                           GROUP BY c.[City] ORDER BY total DESC""")
    assert by_city.rows == [["Abbottsburg", 150.0], ["Absecon", 10.0]]
    assert db.select("SELECT COUNT(*) FROM WideWorldImportersDW.Fact.Sale").rows == [[3]]
    assert db.describe("Fact.Sale")["rows"] == 3 and db.describe("Dimension.City")["name"] == "Dimension_City"
    with pytest.raises(SandboxError):  # a bare "City" is neither database's table
        db.check("SELECT * FROM City")


def test_adding_again_replaces_the_warehouse_tables_but_never_a_transactional_one(sandbox, tmp_path):
    args = (tmp_path / "dw.bak", sandbox, "image", "WideWorldImportersDW")
    add_warehouse_tables(*args, ["Fact.Sale"], log=lambda *_: None, connect=_Conn)
    again = add_warehouse_tables(*args, ["Fact.Sale"], log=lambda *_: None, connect=_Conn)
    assert again["tables"] == {"Fact_Sale": 3}
    conn = sqlite3.connect(sandbox)
    conn.execute('CREATE TABLE "Dimension_City" (x INTEGER)')  # as if a transactional table had this name
    conn.commit()
    conn.close()
    with pytest.raises(ValueError, match="must not replace"):
        add_warehouse_tables(*args, ["Dimension.City"], log=lambda *_: None, connect=_Conn)
    with pytest.raises(ValueError, match="not a table"):
        add_warehouse_tables(*args, ["Fact.Nothing"], log=lambda *_: None, connect=_Conn)
    assert SandboxDB(sandbox).describe("Fact_Sale")["rows"] == 3  # a failed build leaves the sandbox as it was


def test_schema_explorer_counts_only_explicitly_copied_warehouse_tables(sandbox, tmp_path):
    from types import SimpleNamespace

    import networkx as nx

    from eai.workspaces import schema

    add_warehouse_tables(tmp_path / "dw.bak", sandbox, "image", "WideWorldImportersDW",
                         ["Fact.Sale", "Dimension.City"], log=lambda *_: None, connect=_Conn)
    with sqlite3.connect(sandbox) as conn:
        conn.execute("CREATE TABLE Sale (id INTEGER)")
        conn.execute("INSERT INTO Sale VALUES (1)")
    graph = nx.DiGraph()
    for name, source in [("WideWorldImporters.Sales.Sale", "oltp"),
                         ("WideWorldImportersDW.Fact.Sale", "dw"),
                         ("WideWorldImportersDW.Dimension.City", "dw"),
                         ("WideWorldImportersDW.Other.Sale", "dw")]:
        graph.add_node(name, name=name, source=source, layer="data", kind="table")
    box = SimpleNamespace(database=sandbox, dialect="tsql", sources=["oltp"], warehouse={"sources": ["dw"]})
    settings = SimpleNamespace(systems=lambda: {"wwi": ["oltp", "dw"]},
                               sandboxes=lambda **_: {"wwi": box})
    rows = {r["name"]: r["sample_rows"] for r in schema(settings, SimpleNamespace(graph=graph), "wwi")}
    assert rows == {"WideWorldImporters.Sales.Sale": 1, "WideWorldImportersDW.Fact.Sale": 3,
                    "WideWorldImportersDW.Dimension.City": 2, "WideWorldImportersDW.Other.Sale": None}


def test_contradiction_check_resolves_physical_warehouse_names_to_their_source(sandbox, tmp_path):
    from types import SimpleNamespace

    from eai.agents.checks import _graph_lookup
    from eai.graph import GraphStore
    from eai.models import Node

    add_warehouse_tables(tmp_path / 'dw.bak', sandbox, 'image', 'WideWorldImportersDW',
                         ['Fact.Sale'], log=lambda *_: None, connect=_Conn)
    graph = GraphStore('sqlite:///' + (tmp_path / 'alias.db').as_posix())
    graph.replace_all([
        Node(id='data:table:example.fact.sale', name='example.fact.sale', kind='table', layer='data', source='dw'),
        Node(id='bi:table:Fact_Sale', name='Fact_Sale', kind='table', layer='bi', source='report'),
    ], [])
    cfg = SimpleNamespace(database=sandbox, warehouse={'sources': ['dw']})
    ctx = SimpleNamespace(graph=graph, settings=SimpleNamespace(sandboxes=lambda **_: {'sample': cfg}))
    assert _graph_lookup(ctx, 'Fact_Sale')['id'] == 'data:table:example.fact.sale'
    assert _graph_lookup(ctx, 'Missing_Table') is None
