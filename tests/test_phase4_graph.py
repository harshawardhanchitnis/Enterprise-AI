"""Phase 4, signature challenge A: what the graph learned while being tuned on the development cases.

Each test builds a small graph from source text through the real connectors and the graph build.
"""

from eai.connectors.base import FileContext, classpath_path
from eai.connectors.java import JavaConnector
from eai.connectors.powerbi_model import m_column_lineage
from eai.connectors.sql import SqlConnector
from eai.connectors.thymeleaf import ThymeleafConnector
from eai.connectors.tsql import scan
from eai.graph import GraphStore
from eai.graph.build import build_graph
from eai.models import ConnectorResult

PKG = "com.acme.clinic"

JAVA = {
    "model/NamedEntity.java": f"""package {PKG}.model;
@MappedSuperclass
public class NamedEntity {{
    @Column
    private String name;
    public String getName() {{ return this.name; }}
}}""",
    "model/Person.java": f"""package {PKG}.model;
@MappedSuperclass
public class Person {{
    @Column
    private String lastName;
    public String getLastName() {{ return this.lastName; }}
}}""",
    "PetType.java": f"""package {PKG};
import {PKG}.model.NamedEntity;
@Entity
@Table(name = "types")
public class PetType extends NamedEntity {{ }}""",
    "Pet.java": f"""package {PKG};
import {PKG}.model.NamedEntity;
@Entity
@Table(name = "pets")
public class Pet extends NamedEntity {{ }}""",
    "Owner.java": f"""package {PKG};
import {PKG}.model.Person;
@Entity
@Table(name = "owners")
public class Owner extends Person {{ }}""",
    "Formatter.java": f"""package {PKG};
public class Formatter {{
    public String print(PetType type) {{ return type.getName(); }}
    public String petLabel(Pet pet) {{ return pet.getName(); }}
}}""",
    "OwnerApi.java": f"""package {PKG};
@Controller
class OwnerApi {{
    @GetMapping("/owners.json")
    public @ResponseBody Owner one() {{ return null; }}
    @GetMapping("/owners/page")
    public String page() {{ return "owners/list"; }}
}}""",
    "OwnerRepository.java": f"""package {PKG};
import org.springframework.data.jpa.repository.JpaRepository;
public interface OwnerRepository extends JpaRepository<Owner, Integer> {{
    java.util.List<Owner> findByLastNameStartingWith(String lastName);
}}""",
}
SCHEMA = """CREATE TABLE types (id INT PRIMARY KEY, name TEXT);
CREATE TABLE pets (id INT PRIMARY KEY, name TEXT, type_id INT REFERENCES types (id));
CREATE TABLE owners (id INT PRIMARY KEY, last_name TEXT);"""
DATA = "INSERT INTO types (name) VALUES ('cat');\nINSERT INTO owners (last_name) VALUES ('Davis');"
TEMPLATE = """<html xmlns:th="http://www.thymeleaf.org"><body>
<form th:object="${owner}"><input th:field="*{lastName}"/></form>
<td th:text="${pet.name}"></td>
</body></html>"""


def _graph(tmp_path, extra: dict[str, str] | None = None) -> GraphStore:
    raw = ConnectorResult()
    for path, text in JAVA.items():
        raw.extend(JavaConnector().parse(FileContext(source="app", path=f"src/main/java/com/acme/clinic/{path}", text=text)))
    sql = SqlConnector()
    raw.extend(sql.parse(FileContext(source="app", path="src/main/resources/db/schema.sql", text=SCHEMA)))
    raw.extend(sql.parse(FileContext(source="app", path="src/main/resources/db/data.sql", text=DATA)))
    raw.extend(ThymeleafConnector().parse(FileContext(source="app", path="src/main/resources/templates/owners.html",
                                                      text=TEMPLATE)))
    for path, text in (extra or {}).items():
        raw.extend(sql.parse(FileContext(source="db", path=path, text=text, sql_dialect="tsql", database="Shop")))
    store = GraphStore(f"sqlite:///{(tmp_path / 'g.db').as_posix()}")
    store.replace_all(*build_graph(raw.nodes, raw.edges, raw.facts))
    return store


def test_resources_are_named_by_their_classpath_path():
    assert classpath_path("src/main/resources/templates/owners/ownerDetails.html") == "templates/owners/ownerDetails.html"
    assert classpath_path("demo/views.sql") is None


def test_templates_and_derived_queries_depend_on_the_property_they_name(tmp_path):
    g = _graph(tmp_path)
    reached = {i["id"] for i in g.impact(f"code:field:{PKG}.model.Person.lastName")}
    assert "code:template:templates/owners.html" in reached  # th:field="*{lastName}" on the owner form
    assert f"code:method:{PKG}.OwnerRepository.findByLastNameStartingWith" in reached  # Spring Data's derived query


def test_a_json_endpoint_depends_on_the_getters_it_sends(tmp_path):
    g = _graph(tmp_path)
    reached = {i["id"] for i in g.impact(f"code:field:{PKG}.model.Person.lastName")}
    assert "code:endpoint:GET /owners.json" in reached  # @ResponseBody Owner: getLastName() becomes a JSON field
    assert "code:endpoint:GET /owners/page" not in reached  # a view name, no JSON


def test_the_data_script_is_a_node_that_writes_named_columns(tmp_path):
    g = _graph(tmp_path)
    assert "data:script:db/data.sql" in g.graph
    reached = {i["id"] for i in g.impact("data:column:types.name")}
    assert "data:script:db/data.sql" in reached


def test_an_inherited_field_is_followed_only_for_the_entity_whose_mapping_changed(tmp_path):
    g = _graph(tmp_path)
    reached = {i["id"] for i in g.impact("data:column:types.name")}
    assert f"code:field:{PKG}.model.NamedEntity.name" in reached
    assert f"code:method:{PKG}.Formatter.print" in reached  # type.getName() on a PetType
    assert f"code:method:{PKG}.Formatter.petLabel" not in reached  # pet.getName(): Pet's own name column
    assert "code:template:templates/owners.html" not in reached  # ${pet.name}: also Pet's
    assert f"code:class:{PKG}.PetType" not in reached  # its mapping is known column by column: no table-level guess


def test_scan_tells_columns_from_table_names_and_reads_dynamic_sql():
    s = scan("""SELECT d.[Customer Key] FROM Dimension.Customer AS d WHERE [Table Name] = N'Customer';
                SET @sql = N'SELECT c.CustomerName FROM Sales.Customers AS c'; EXEC (@sql);
                INSERT INTO Fact.Sale SELECT * FROM Staging.Sale;""")
    assert "customer key" in s.names and "customer" not in s.names  # the table's name is not a column
    assert "customername" in s.names and s.dynamic.reads == {"sales.customers"}
    assert s.star_tables == {"fact.sale", "staging.sale"}


def test_code_that_never_names_a_column_is_not_affected_by_it(tmp_path):
    procs = {
        "Customers.sql": "CREATE TABLE Sales.Customers (CustomerID INT, CustomerName NVARCHAR(100), City NVARCHAR(50));",
        "ByName.sql": "CREATE PROCEDURE Sales.ByName AS SELECT CustomerName FROM Sales.Customers;",
        "ByCity.sql": "CREATE PROCEDURE Sales.ByCity AS SELECT City FROM Sales.Customers;",
        "Copy.sql": "CREATE PROCEDURE Sales.CopyAll AS SELECT * FROM Sales.Customers;",
        "Dyn.sql": "CREATE PROCEDURE Sales.Dyn AS EXEC (N'SELECT CustomerName FROM Sales.Customers');",
        "Caller.sql": "CREATE PROCEDURE Sales.Caller AS EXEC Sales.ByName;",
    }
    g = _graph(tmp_path, procs)
    reached = {i["id"]: i for i in g.impact("data:column:shop.sales.customers.customername")}
    assert {"data:procedure:shop.sales.byname", "data:procedure:shop.sales.copyall", "data:procedure:shop.sales.dyn"} <= set(reached)
    assert "data:procedure:shop.sales.bycity" not in reached  # reads the table, never names the column
    assert "data:procedure:shop.sales.caller" not in reached  # ByName's body changes, its interface does not
    assert reached["data:procedure:shop.sales.dyn"]["confidence"] == "possible"  # found only in dynamic SQL


def test_a_history_table_changes_with_its_system_versioned_table(tmp_path):
    procs = {
        "Customers.sql": "CREATE TABLE Sales.Customers (CustomerID INT, CustomerName NVARCHAR(100)) "
                         "WITH (SYSTEM_VERSIONING = ON (HISTORY_TABLE = [Sales].[Customers_Archive]));",
        "Archive.sql": "CREATE TABLE Sales.Customers_Archive (CustomerID INT, CustomerName NVARCHAR(100));",
    }
    g = _graph(tmp_path, procs)
    reached = {i["id"] for i in g.impact("data:column:shop.sales.customers.customername")}
    assert "data:column:shop.sales.customers_archive.customername" in reached


def test_native_query_columns_are_traced_to_their_source_columns():
    m = ('let Source = Sql.Database(".", "DW", [Query="SELECT Customer, SUM([Total Excluding Tax]) AS Total, '
         'Location.Lat AS Latitude FROM Fact.Sale S JOIN Dimension.Customer C ON S.[Customer Key] = C.[Customer Key] '
         'GROUP BY Customer, Location.Lat"]) in Source')
    outputs, used = m_column_lineage(m)
    assert ("dw.fact.sale", "total excluding tax") in outputs["total"]
    assert ("dw.dimension.customer", "customer") in outputs["customer"]
    assert ("dw.fact.sale", "location") in outputs["latitude"]  # Location.Lat: a property of the column Location
    assert ("dw.fact.sale", "customer key") in used and ("dw.dimension.customer", "customer key") in used
