from eai.graph import GraphStore


def _edges(store: GraphStore, etype: str) -> dict[tuple[str, str], str]:
    return {(s, d): data["confidence"] for s, d, data in store.graph.edges(data=True) if data["type"] == etype}


def test_jpa_entities_and_fields_link_to_sql(indexed):
    settings, _ = indexed
    maps = _edges(GraphStore(settings.graph_db_url), "maps_to")
    assert maps[("code:class:com.acme.shop.Customer", "data:table:customers")] == "verified"
    assert ("code:field:com.acme.shop.Customer.phone", "data:column:customers.phone") in maps
    # inherited from @MappedSuperclass Party, default naming fullName -> full_name
    assert ("code:field:com.acme.shop.Party.fullName", "data:column:customers.full_name") in maps
    # explicit @Column(name = "email_address")
    assert ("code:field:com.acme.shop.Party.email", "data:column:customers.email_address") in maps
    # @OneToMany @JoinColumn lives on the other side's table; @ManyToOne defaults to <field>_id
    assert ("code:field:com.acme.shop.Customer.orders", "data:column:orders.customer_id") in maps
    assert ("code:field:com.acme.shop.Order.customer", "data:column:orders.customer_id") in maps


def test_inherited_library_method_downgrades_to_possible(indexed):
    settings, _ = indexed
    calls = _edges(GraphStore(settings.graph_db_url), "calls")
    # findById comes from Spring Data's JpaRepository, not our code: link to the repository class, marked possible
    assert calls[("code:method:com.acme.shop.CustomerController.get",
                  "code:class:com.acme.shop.CustomerRepository")] == "possible"
    assert calls[("code:method:com.acme.shop.CustomerController.phone",
                  "code:method:com.acme.shop.Customer.getPhone")] == "verified"


def test_impact_crosses_code_and_data_layers(indexed):
    settings, _ = indexed
    impacted = {i["id"]: i for i in GraphStore(settings.graph_db_url).impact("data:column:customers.phone")}
    assert "data:view:reporting.v_customer_phones" in impacted            # SQL view reads the column
    assert "code:field:com.acme.shop.Customer.phone" in impacted          # JPA field maps to it
    assert "code:method:com.acme.shop.Customer.getPhone" in impacted      # method reads the field
    assert "code:method:com.acme.shop.CustomerController.phone" in impacted   # caller of the getter
    endpoint = impacted["code:endpoint:GET /customers/phone/{id}"]        # the HTTP endpoint above it
    assert [step["type"] for step in endpoint["via"]] == ["maps_to", "uses", "calls", "handled_by"]
    assert "data:view:reporting.v_order_totals" not in impacted           # reads other columns only


def test_contains_edges_carry_no_impact(indexed):
    settings, _ = indexed
    impacted = {i["id"] for i in GraphStore(settings.graph_db_url).impact("code:method:com.acme.shop.Customer.addOrder")}
    assert "code:class:com.acme.shop.Customer" not in impacted


def test_search_nodes_prefers_exact_names(indexed):
    settings, _ = indexed
    hits = GraphStore(settings.graph_db_url).search_nodes("customers.phone")
    assert hits[0]["id"] == "data:column:customers.phone"
