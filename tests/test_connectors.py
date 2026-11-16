from pathlib import Path

from eai.connectors import FileContext
from eai.connectors.base import line_slice, snake_case
from eai.connectors.docs import DocsConnector
from eai.connectors.java import JavaConnector
from eai.connectors.sql import SqlConnector, split_statements

MINI = Path(__file__).parent / "fixtures" / "mini"


def _parse(connector, rel_root: Path, rel: str, **kw):
    text = (rel_root / rel).read_text(encoding="utf-8")
    return connector.parse(FileContext(source="shop", path=rel, text=text, commit="abcdef1234", **kw)), text


def test_java_endpoints_and_handlers():
    result, _ = _parse(JavaConnector(), MINI / "app", "src/com/acme/shop/CustomerController.java")
    endpoints = {n.name for n in result.nodes if n.kind == "endpoint"}
    assert endpoints == {"GET /customers/{id}", "POST /customers", "GET /customers/phone/{id}",
                         "GET /customers/contact/{id}"}
    handled = {(e.src.split(":", 2)[2], e.dst.rsplit(".", 1)[-1]) for e in result.edges if e.type == "handled_by"}
    assert ("GET /customers/{id}", "get") in handled
    assert ("POST /customers", "create") in handled


def test_java_calls_injection_and_receivers():
    result, _ = _parse(JavaConnector(), MINI / "app", "src/com/acme/shop/CustomerController.java")
    calls = {(e.src.rsplit(".", 1)[-1], e.dst.split(":", 2)[2]) for e in result.edges if e.type == "calls"}
    assert ("get", "com.acme.shop.CustomerRepository.findById") in calls      # this.customers.findById
    assert ("create", "com.acme.shop.CustomerRepository.save") in calls      # customers.save (field)
    assert ("phone", "com.acme.shop.Customer.getPhone") in calls             # local variable receiver
    assert ("phone", "com.acme.shop.CustomerController.get") in calls        # call on this
    injects = [e for e in result.edges if e.type == "injects"]
    assert injects and injects[0].dst == "code:class:com.acme.shop.CustomerRepository"


def test_java_passages_have_exact_lines():
    result, text = _parse(JavaConnector(), MINI / "app", "src/com/acme/shop/Customer.java")
    method = next(p for p in result.passages if p.symbol == "com.acme.shop.Customer.getPhone")
    assert method.id == f"shop@abcdef1:src/com/acme/shop/Customer.java#L{method.start_line}-L{method.end_line}"
    assert line_slice(text, method.start_line, method.end_line) in method.text
    assert "public String getPhone()" in line_slice(text, method.start_line, method.end_line)
    cls = next(p for p in result.passages if p.kind == "class")
    assert "JPA entity mapped to table: customers" in cls.text


def test_java_jpa_facts():
    result, _ = _parse(JavaConnector(), MINI / "app", "src/com/acme/shop/Customer.java")
    fact = result.facts[0]
    assert fact["entity"] and fact["table"] == "customers" and fact["superclass"] == "com.acme.shop.Party"
    orders = next(f for f in fact["fields"] if f["name"] == "orders")
    assert orders["relation"] == "OneToMany" and orders["join_column"] == "customer_id"
    assert orders["targets"] == ["com.acme.shop.Order"]


def test_spring_data_repository_manages_entity():
    result, _ = _parse(JavaConnector(), MINI / "app", "src/com/acme/shop/CustomerRepository.java")
    manages = [e for e in result.edges if e.type == "manages"]
    assert manages[0].dst == "code:class:com.acme.shop.Customer"


def test_split_statements_respects_strings_comments_and_dollar_quotes():
    text = (MINI / "app" / "db" / "schema.sql").read_text(encoding="utf-8")
    stmts = split_statements(text, "postgres")
    assert len(stmts) == 4  # two tables, one index, one function with a ';' inside $$ ... $$
    table_sql, start, end = stmts[0]
    assert table_sql.startswith("-- Shop schema") or table_sql.startswith("CREATE TABLE customers")
    assert "'n/a; unknown'" in table_sql
    assert text.splitlines()[end - 1].strip() == ");"
    assert "SELECT COUNT(*) FROM orders" in stmts[3][0]


def test_sql_tables_columns_and_foreign_keys():
    result, _ = _parse(SqlConnector(), MINI / "app", "db/schema.sql", sql_dialect="postgres")
    tables = {n.name for n in result.nodes if n.kind == "table"}
    assert tables == {"customers", "orders"}
    cols = {n.name for n in result.nodes if n.kind == "column"}
    assert {"customers.phone", "customers.email_address", "orders.customer_id"} <= cols
    fks = {(e.src, e.dst) for e in result.edges if e.type == "references"}
    assert ("data:column:orders.customer_id", "data:column:customers.id") in fks
    assert ("data:table:orders", "data:table:customers") in fks


def test_sql_view_column_lineage():
    result, _ = _parse(SqlConnector(), MINI / "analytics", "views.sql", sql_dialect="postgres")
    reads = {(e.src, e.dst) for e in result.edges if e.type == "reads"}
    assert ("data:view:reporting.v_customer_phones", "data:table:customers") in reads
    assert ("data:view:reporting.v_customer_phones", "data:column:customers.phone") in reads
    assert ("data:view:reporting.v_order_totals", "data:column:orders.total") in reads
    assert ("data:view:reporting.v_order_totals", "data:column:customers.full_name") in reads


def test_docs_sections_skip_fenced_headings_and_badges():
    result, _ = _parse(DocsConnector(), MINI / "docs", "notes.md")
    titles = [p.symbol for p in result.passages]
    assert titles == ["Shop notes", "Shop notes > Customers", "Shop notes > Orders"]


def test_snake_case_matches_spring_naming():
    assert snake_case("firstName") == "first_name"
    assert snake_case("birthDate") == "birth_date"
    assert snake_case("URLPath") == "url_path"


def test_an_annotated_field_gets_its_own_passage_and_its_node_points_there():
    result, text = _parse(JavaConnector(), MINI / "app", "src/com/acme/shop/Customer.java")
    field = next(p for p in result.passages if p.symbol == "com.acme.shop.Customer.orders")
    assert field.kind == "field" and "@JoinColumn(name = \"customer_id\")" in field.text
    assert "Field of the JPA entity Customer (table customers)" in field.text
    assert line_slice(text, field.start_line, field.end_line) in field.text
    node = next(n for n in result.nodes if n.id.endswith("field:com.acme.shop.Customer.orders"))
    cls = next(p for p in result.passages if p.kind == "class")
    assert node.passage_id == field.id and node.props["class_passage"] == cls.id


def test_an_index_is_listed_with_its_table():
    sql = ("CREATE TABLE pets (id INT PRIMARY KEY, name TEXT, owner_id INT);\n"
           "CREATE UNIQUE INDEX IF NOT EXISTS unique_owner_pet_name ON pets (owner_id, LOWER(name));\n")
    result = SqlConnector().parse(FileContext(source="db", path="schema.sql", text=sql, commit="abcdef1234",
                                              sql_dialect="postgres"))
    assert [p.kind for p in result.passages] == ["table"]  # no passage of its own: it crowded out answers
    assert "Index: unique_owner_pet_name (UNIQUE) ON pets (owner_id, LOWER(name)) (line 2)" in result.passages[0].text
