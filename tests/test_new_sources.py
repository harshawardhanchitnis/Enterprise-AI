"""What the graph learned from Shopizer (Java) and the Data Warehouse and Analytics Project (T-SQL, SSIS, PBIX).

Each test builds a small graph from source text through the real connectors and the graph build.
"""

from eai.connectors.base import FileContext, input_file
from eai.connectors.java import JavaConnector
from eai.connectors.sql import SqlConnector, statement_sources
from eai.connectors.ssis import SsisConnector
from eai.graph import GraphStore
from eai.graph.build import build_graph
from eai.models import ConnectorResult, Edge, Node

PKG = "com.acme.shop"
JAVA = {
    "OrderApi.java": f"""package {PKG};
@RestController
@RequestMapping("/api")
public class OrderApi {{
    private OrderFacade orderFacade;
    @GetMapping("/private/orders/customers/{{id}}")
    public OrderList list(Long id, Integer start, Integer count) {{
        return orderFacade.getOrders(id, start, count);
    }}
    @GetMapping("/auth/orders")
    public OrderList list(Integer page, Integer count) {{
        return orderFacade.getOrders(page, count);
    }}
}}""",
    "OrderFacade.java": f"""package {PKG};
public interface OrderFacade {{
    OrderList getOrders(Long customer, int start, int count);
    OrderList getOrders(int page, int count);
}}""",
    "OrderFacadeImpl.java": f"""package {PKG};
public class OrderFacadeImpl implements OrderFacade {{
    private OrderService orderService;
    public OrderList getOrders(Long customer, int start, int count) {{
        return this.getOrders(new Criteria(customer, start, count));
    }}
    public OrderList getOrders(int page, int count) {{ return null; }}
    private OrderList getOrders(Criteria criteria) {{ return orderService.listByStore(criteria); }}
}}""",
    "OrderService.java": f"""package {PKG};
public interface OrderService {{ OrderList listByStore(Criteria criteria); }}""",
    "OrderServiceImpl.java": f"""package {PKG};
public class OrderServiceImpl implements OrderService {{
    public OrderList listByStore(Criteria criteria) {{ return null; }}
}}""",
    "Order.java": f"""package {PKG};
@Entity
@Table(name = "ORDERS")
public class Order {{ @Column(name = "CUSTOMER_ID") private Long customerId; }}""",
    "OrderList.java": f"package {PKG};\npublic class OrderList {{ }}",
    "Criteria.java": f"package {PKG};\npublic class Criteria {{ public Criteria(Long c, int s, int n) {{ }} }}",
}


def _store(tmp_path, raw: ConnectorResult, systems: dict[str, str] | None = None) -> GraphStore:
    store = GraphStore(f"sqlite:///{(tmp_path / 'g.db').as_posix()}")
    store.replace_all(*build_graph(raw.nodes, raw.edges, raw.facts, systems))
    return store


def _java() -> ConnectorResult:
    raw = ConnectorResult()
    for path, text in JAVA.items():
        raw.extend(JavaConnector().parse(FileContext(source="shop", path=f"src/main/java/com/acme/shop/{path}", text=text)))
    return raw


def test_java_only_system_is_visible_in_the_estate_overview(tmp_path):
    from eai.workspaces import estate_overview

    graph = _store(tmp_path, _java())
    result = estate_overview(graph, {"shop"}, system_groups={"storefront": ["shop"]})
    assert result["total"] > 0
    assert any(n["kind"] == "endpoint" and "/auth/orders" in n["name"] for n in result["nodes"])
    assert result["groups"]["storefront"]["class"] > 0


def test_each_overload_is_its_own_method_and_an_endpoint_leads_to_its_own(tmp_path):
    g = _store(tmp_path, _java())
    first, second = f"code:method:{PKG}.OrderApi.list", f"code:method:{PKG}.OrderApi.list~2"
    assert g.graph.nodes[first]["props"]["signature"] == "list(Long, Integer, Integer)"
    assert g.graph.nodes[second]["props"]["signature"] == "list(Integer, Integer)"
    assert g.graph.nodes[second]["props"]["overload_of"] == first
    handlers = {u: v for u, v, d in g.graph.edges(data=True) if d["type"] == "handled_by"}
    assert handlers == {"code:endpoint:GET /api/private/orders/customers/{id}": first,
                        "code:endpoint:GET /api/auth/orders": second}


def test_a_call_reaches_the_overload_with_its_argument_count_and_the_class_that_implements_it(tmp_path):
    g = _store(tmp_path, _java())
    reached = {i["id"]: i for i in g.dependencies("code:endpoint:GET /api/private/orders/customers/{id}", 8)}
    facade, impl = f"code:method:{PKG}.OrderFacade.getOrders", f"code:method:{PKG}.OrderFacadeImpl.getOrders"
    assert facade in reached and f"{facade}~2" not in reached  # three arguments: the three-parameter overload only
    assert reached[impl]["via"][-1]["type"] == "implemented_by" and reached[impl]["confidence"] == "verified"
    # the public overload calls the private one-parameter overload of the same name, which calls the service
    assert f"{impl}~3" in reached and f"{impl}~2" not in reached
    assert f"code:method:{PKG}.OrderService.listByStore" in reached
    assert reached[f"code:method:{PKG}.OrderServiceImpl.listByStore"]["via"][-1]["type"] == "implemented_by"
    # the other endpoint takes the other path
    other = {i["id"] for i in g.dependencies("code:endpoint:GET /api/auth/orders", 8)}
    assert f"{facade}~2" in other and f"{impl}~2" in other and f"{impl}~3" not in other


def test_a_name_is_never_matched_across_systems(tmp_path):
    raw = _java()
    raw.extend(SqlConnector().parse(FileContext(source="wwi", path="Sales/Orders.sql", sql_dialect="tsql",
                                                database="WideWorldImporters",
                                                text="CREATE TABLE Sales.Orders (OrderID INT, CustomerID INT);")))
    entity, table = f"code:class:{PKG}.Order", "data:table:wideworldimporters.sales.orders"
    unscoped = _store(tmp_path, raw)
    assert unscoped.graph.has_edge(entity, table)  # the old behaviour: the only table named "orders" anywhere
    scoped = _store(tmp_path, raw, {"shop": "shop", "wwi": "wideworldimporters"})
    assert not scoped.graph.has_edge(entity, table)
    same = _store(tmp_path, raw, {"shop": "one", "wwi": "one"})  # the same system: still linked
    assert same.graph.has_edge(entity, table)


PACKAGE = """<?xml version="1.0"?>
<DTS:Executable xmlns:DTS="www.microsoft.com/SqlServer/Dts" DTS:refId="Package" DTS:ExecutableType="Microsoft.Package"
  DTS:ObjectName="Package1">
  <DTS:ConnectionManagers>
    <DTS:ConnectionManager DTS:refId="Package.ConnectionManagers[sales csv]" DTS:CreationName="FLATFILE"
      DTS:DTSID="{11111111-1111-1111-1111-111111111111}" DTS:ObjectName="sales csv">
      <DTS:ObjectData><DTS:ConnectionManager DTS:ConnectionString="C:\\Data\\source_crm\\sales_details.csv"/></DTS:ObjectData>
    </DTS:ConnectionManager>
    <DTS:ConnectionManager DTS:refId="Package.ConnectionManagers[dw]" DTS:CreationName="OLEDB"
      DTS:DTSID="{22222222-2222-2222-2222-222222222222}" DTS:ObjectName="dw">
      <DTS:ObjectData><DTS:ConnectionManager
        DTS:ConnectionString="Data Source=SRV;Initial Catalog=DataWarehouse_Dev;Provider=MSOLEDBSQL.1;"/></DTS:ObjectData>
    </DTS:ConnectionManager>
  </DTS:ConnectionManagers>
  <DTS:Executables>
    <DTS:Executable DTS:refId="Package\\Load sales" DTS:ExecutableType="Microsoft.Pipeline" DTS:ObjectName="Load sales">
      <DTS:ObjectData><pipeline><components>
        <component refId="c1" componentClassID="Microsoft.FlatFileSource" name="sales Source">
          <connections><connection connectionManagerID="Package.ConnectionManagers[sales csv]"/></connections>
        </component>
        <component refId="c2" componentClassID="Microsoft.OLEDBDestination" name="bronze sales">
          <properties><property name="OpenRowset">[bronze].[crm_sales_details]</property></properties>
          <connections><connection connectionManagerID="Package.ConnectionManagers[dw]"/></connections>
        </component>
      </components></pipeline></DTS:ObjectData>
    </DTS:Executable>
  </DTS:Executables>
</DTS:Executable>"""

WAREHOUSE = {
    "bronze.sql": """CREATE TABLE bronze.crm_sales_details (sls_ord_num NVARCHAR(50), sls_sales INT);
GO
CREATE TABLE bronze.crm_cust_info (cst_id INT);
GO
CREATE OR ALTER PROCEDURE bronze.load_bronze AS
BEGIN
    TRUNCATE TABLE bronze.crm_cust_info;
    BULK INSERT bronze.crm_cust_info FROM "C:\\Users\\me\\datasets\\source_crm\\cust_info.csv" WITH (FIRSTROW = 2);
    TRUNCATE TABLE bronze.crm_sales_details;
    BULK INSERT bronze.crm_sales_details FROM 'C:\\Users\\me\\datasets\\source_crm\\sales_details.csv' WITH (FIRSTROW = 2);
END""",
    "silver.sql": """CREATE TABLE silver.crm_sales_details (sls_ord_num NVARCHAR(50), sls_sales INT);
GO
CREATE TABLE silver.crm_cust_info (cst_id INT);
GO
CREATE OR ALTER PROCEDURE silver.load_silver AS
BEGIN
    TRUNCATE TABLE silver.crm_cust_info;
    INSERT INTO silver.crm_cust_info (cst_id) SELECT cst_id FROM bronze.crm_cust_info;
    TRUNCATE TABLE silver.crm_sales_details;
    INSERT INTO silver.crm_sales_details (sls_ord_num, sls_sales)
    SELECT sls_ord_num, sls_sales FROM bronze.crm_sales_details;
END""",
    "gold.sql": """CREATE VIEW gold.fact_sales AS
SELECT sd.sls_ord_num AS order_number, sd.sls_sales AS sales_amount FROM silver.crm_sales_details sd;""",
}


def _warehouse() -> ConnectorResult:
    raw = ConnectorResult()
    for path, text in WAREHOUSE.items():
        raw.extend(SqlConnector().parse(FileContext(source="dwh-sql", path=path, text=text, sql_dialect="tsql",
                                                    database="DataWarehouse")))
    for name in ("Load_CRM_SalesDetails", "Load_CRM_CustInfo"):  # two files that share the object name "Package1"
        raw.extend(SsisConnector().parse(FileContext(source="dwh-etl", path=f"{name}.dtsx", text=PACKAGE)))
    return raw


def test_a_file_path_is_named_by_its_folder_and_file():
    assert input_file("C:\\Data\\source_crm\\sales_details.csv") == \
        ("data:file:source_crm/sales_details.csv", "source_crm/sales_details.csv")
    assert input_file('"C:/Users/me/datasets/source_crm/Sales_Details.csv"')[1] == "source_crm/sales_details.csv"


def test_a_routine_with_several_loading_statements_pairs_each_table_with_its_own_source():
    pairs = statement_sources(WAREHOUSE["silver.sql"].split("GO\n")[-1])
    assert pairs == {"silver.crm_cust_info": ["bronze.crm_cust_info"],
                     "silver.crm_sales_details": ["bronze.crm_sales_details"]}
    files = statement_sources(WAREHOUSE["bronze.sql"].split("GO\n")[-1])
    assert files == {"bronze.crm_cust_info": ["source_crm/cust_info.csv"],
                     "bronze.crm_sales_details": ["source_crm/sales_details.csv"]}
    assert statement_sources("INSERT INTO a (x) SELECT x FROM b;") == {}  # one statement: nothing to pair


def test_packages_are_known_by_their_file_and_read_the_flat_file(tmp_path):
    g = _store(tmp_path, _warehouse(), {"dwh-sql": "dw", "dwh-etl": "dw"})
    packages = sorted(n for n, d in g.graph.nodes(data=True) if d.get("kind") == "package")
    assert packages == ["etl:package:dwh-etl/Load_CRM_CustInfo", "etl:package:dwh-etl/Load_CRM_SalesDetails"]
    flow = "etl:data_flow:dwh-etl/Load_CRM_SalesDetails/Load sales"
    edges = {(v, d["type"], d["confidence"]) for _, v, d in g.graph.out_edges(flow, data=True)}
    assert ("data:file:source_crm/sales_details.csv", "reads", "verified") in edges
    # the package connects to DataWarehouse_Dev; the scripts create DataWarehouse: matched, but as a guess
    table = "data:table:datawarehouse.bronze.crm_sales_details"
    assert (table, "writes", "possible") in edges
    named = [d["props"]["named_database"] for _, v, d in g.graph.out_edges(flow, data=True) if v == table]
    assert named == ["datawarehouse_dev"]


def test_a_column_is_traced_through_the_loaders_of_its_table_to_its_own_input_file(tmp_path):
    g = _store(tmp_path, _warehouse(), {"dwh-sql": "dw", "dwh-etl": "dw"})
    walk = {i["id"]: i for i in g.dependencies("data:column:datawarehouse.gold.fact_sales.sales_amount", 10)}
    silver = "data:column:datawarehouse.silver.crm_sales_details.sls_sales"
    assert walk[silver]["confidence"] == "verified"
    for step in ("data:procedure:datawarehouse.silver.load_silver", "data:table:datawarehouse.bronze.crm_sales_details",
                 "data:procedure:datawarehouse.bronze.load_bronze", "data:file:source_crm/sales_details.csv",
                 "etl:data_flow:dwh-etl/Load_CRM_SalesDetails/Load sales"):
        assert walk[step]["confidence"] == "possible", step  # loaders are linked to tables, not to columns
    # the procedures also load the customer table, from its own file: not part of this column's lineage
    assert "data:table:datawarehouse.bronze.crm_cust_info" not in walk
    assert "data:file:source_crm/cust_info.csv" not in walk


def test_build_graph_without_systems_behaves_as_before():
    nodes = [Node(id="code:class:a.B", kind="class", layer="code", name="B", source="s1"),
             Node(id="data:table:db.s.t", kind="table", layer="data", name="db.s.t", source="s2")]
    edges = [Edge(src="code:class:a.B", dst="data:table:t", type="reads", evidence="e")]
    _, kept = build_graph(nodes, edges, [])
    assert [(e.dst, e.confidence) for e in kept] == [("data:table:db.s.t", "verified")]
