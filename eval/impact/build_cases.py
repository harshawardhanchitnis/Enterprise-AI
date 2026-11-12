"""Writes eval/impact/cases.jsonl: the ground truth for signature challenge A (cross-layer change impact).

Written by hand on 12 November 2026 from the source files themselves (text search and reading each hit in
the PetClinic repository, the team's analytics views and Power BI project, and the WideWorldImporters
OLTP, warehouse, SSIS and .pbix files), not from the dependency graph's output. The graph was consulted
only to spell each object's ID the way the graph names objects, so the scorer can match them; objects the
graph has no node for (Thymeleaf templates, the PetClinic data script) get an ID in the same style.

These are development cases: the tuner may read them. Held-out cases (Phase 5) must be written by
someone else.

Granularity: one entry per object a reviewer would open: a table, view, procedure, function, SSIS data
flow or task, Java field, method, endpoint or template, Power BI table, measure or visual, API schema,
document section. Columns count as their table or view. The changed object and the table holding a
changed column are not scored.

Levels:
  must      depends on the changed element directly, or through objects that pass it on under the same
            name; it breaks, or shows wrong results, unless it is changed too. A miss lowers recall.
  may       touched only through an alias that shields it, through a container, through a related
            object the stated change leaves alone, or a separate application on the same model. Neither
            rewarded nor penalised.
  must_not  a near-miss a name-based or table-level guess would report (same name elsewhere, same table
            but another column). Reported, it is a false positive, like any unlabelled object.

Run it to (re)write the JSONL; the JSONL is what the scorer reads and what the freeze commit fixes.
"""

import json
from pathlib import Path

PC = "org.springframework.samples.petclinic"
OUT = Path(__file__).with_name("cases.jsonl")


def m(cls: str, name: str) -> str:
    return f"code:method:{PC}.{cls}.{name}"


def f(cls: str, name: str) -> str:
    return f"code:field:{PC}.{cls}.{name}"


def tpl(path: str) -> str:
    return f"code:template:templates/{path}"


def item(ref: str, why: str, path: str = "") -> dict:
    return {"ref": ref, "why": why, **({"path": path} if path else {})}


WWI = "wideworldimporters"
DW = "wideworldimportersdw"

CASES = [
    {
        "id": "PA1", "system": "petclinic", "start": "data:column:owners.telephone",
        "question": "We are renaming owners.telephone to phone_number. What breaks across SQL, code and Power BI?",
        "change": "Rename the column owners.telephone to phone_number.",
        "assumption": "Only the column is renamed; whatever selects it by name must change or alias it.",
        "must": [
            item("data:view:analytics.v_owner_contacts", "selects and groups by o.telephone", "demo-estate/analytics/views.sql"),
            item(f("owner.Owner", "telephone"), "JPA maps the field to column telephone by default (no @Column)", "owner/Owner.java:65"),
            item("data:script:db/postgres/data.sql", "the sample-data INSERTs name the column", "src/main/resources/db/postgres/data.sql"),
            item("bi:table:ClinicOperations/Owner Contacts", "column telephone, sourceColumn telephone of the view (passed on unaliased)", "Owner Contacts.tmdl"),
            item("bi:measure:ClinicOperations/Owner Contacts.Owners Without Phone", "ISBLANK('Owner Contacts'[telephone])", "Owner Contacts.tmdl"),
            item("bi:visual:ClinicOperations/Front Desk/calllist", "shows Owner Contacts.telephone", "frontdesk/visuals/calllist"),
            item("bi:visual:ClinicOperations/Front Desk/nophone", "card on [Owners Without Phone]", "frontdesk/visuals/nophone"),
        ],
        "may": [
            item(m("owner.Owner", "getTelephone"), "uses the field, which can keep its name with @Column"),
            item(m("owner.Owner", "setTelephone"), "uses the field"),
            item(m("owner.Owner", "toString"), "uses the field"),
            item(f"code:class:{PC}.owner.Owner", "container of the field"),
            item(tpl("owners/createOrUpdateOwnerForm.html"), "binds the property telephone"),
            item(tpl("owners/ownerDetails.html"), "shows *{telephone}"),
            item(tpl("owners/ownersList.html"), "shows ${owner.telephone}"),
            item("code:endpoint:POST /owners/new", "binds Owner"), item("code:endpoint:POST /owners/{ownerId}/edit", "binds Owner"),
            item("code:endpoint:GET /owners/{ownerId}", "renders ownerDetails"), item("code:endpoint:GET /owners", "renders ownersList"),
            item("code:endpoint:GET /owners/new", "renders the owner form"), item("code:endpoint:GET /owners/{ownerId}/edit", "renders the owner form"),
            item("doc:section:context/glossary.md#clinic-glossary-owner", "describes the owner's telephone"),
            item("api:schema:petclinic-api/spring-petclinic/OwnerFields", "REST app's owner schema has telephone"),
            item("api:schema:petclinic-api/spring-petclinic/Owner", "REST app's owner schema"),
            item("bi:page:ClinicOperations/Front Desk", "container"), item("bi:report:ClinicOperations", "container"),
            item("bi:model:ClinicOperations", "container"),
        ],
        "must_not": [
            item("data:view:analytics.v_visits_by_month", "no owners column"),
            item("data:view:analytics.v_vet_specialty_counts", "vets only"),
            item("bi:measure:ClinicOperations/Owner Contacts.Owners", "counts owner_id"),
            item("bi:measure:ClinicOperations/Owner Contacts.Pets per Owner", "pet_count and [Owners]"),
            item("bi:visual:ClinicOperations/Front Desk/petsperowner", "card on [Pets per Owner]"),
            item("bi:table:ClinicOperations/Visits by Month", "another view"),
            item(f("owner.Owner", "address"), "same table, other column"), item(f("owner.Owner", "city"), "same table, other column"),
        ],
    },
    {
        "id": "PA2", "system": "petclinic", "start": "data:column:types.name",
        "question": "If the pet types table's name column is renamed to type_name, what is affected?",
        "change": "Rename the column types.name to type_name.",
        "assumption": "Only the column is renamed. PetType inherits its name field from NamedEntity, which Pet and "
                      "Specialty share; only PetType's mapping breaks (fixed with @AttributeOverride).",
        "must": [
            item("data:view:analytics.v_visits_by_month", "t.name AS pet_type", "demo-estate/analytics/views.sql"),
            item(f("model.NamedEntity", "name"), "PetType's mapping of the inherited field to column name breaks", "model/NamedEntity.java"),
            item("data:script:db/postgres/data.sql", "INSERT INTO types (name) ...", "src/main/resources/db/postgres/data.sql"),
            item("bi:table:ClinicOperations/Pet Types", "imports public.types, column name (sourceColumn name)", "Pet Types.tmdl"),
        ],
        "may": [
            item(m("model.NamedEntity", "getName"), "uses the field"), item(m("model.NamedEntity", "setName"), "uses the field"),
            item(m("model.NamedEntity", "toString"), "uses the field"),
            item(f"code:class:{PC}.model.NamedEntity", "container"), item(f"code:class:{PC}.owner.PetType", "the entity whose mapping changes"),
            item(m("owner.PetTypeFormatter", "print"), "petType.getName()"), item(m("owner.PetTypeFormatter", "parse"), "type.getName()"),
            item(f"code:class:{PC}.owner.PetTypeFormatter", "container"),
            item(m("owner.PetTypeRepository", "findPetTypes"), "JPQL ORDER BY ptype.name (attribute name, unchanged)"),
            item(m("owner.PetController", "populatePetTypes"), "lists pet types for the forms"),
            item(tpl("owners/ownerDetails.html"), "${pet.type}"), item(tpl("pets/createOrUpdatePetForm.html"), "type select"),
            item(tpl("pets/createOrUpdateVisitForm.html"), "${pet.type}"),
            item("code:endpoint:GET /owners/{ownerId}/pets/new", "pet form with types"), item("code:endpoint:POST /owners/{ownerId}/pets/new", "pet form"),
            item("code:endpoint:GET /owners/{ownerId}/pets/{petId}/edit", "pet form"), item("code:endpoint:POST /owners/{ownerId}/pets/{petId}/edit", "pet form"),
            item("bi:table:ClinicOperations/Visits by Month", "pet_type values come from types.name; the view's alias shields its name"),
            item("bi:visual:ClinicOperations/Visit Trends/visitsline", "plots by pet_type"),
            item("bi:page:ClinicOperations/Visit Trends", "container"), item("bi:report:ClinicOperations", "container"),
            item("bi:model:ClinicOperations", "container (the relationship on Pet Types[name])"),
            item("doc:section:context/glossary.md#clinic-glossary-pet-type", "describes pet types, if present"),
        ],
        "must_not": [
            item(m("owner.Owner", "getPet"), "compares pet names, not pet type names"),
            item(m("vet.Vet", "getSpecialties"), "sorts specialties by name"),
            item(m("owner.PetValidator", "validate"), "pet name"),
            item("data:view:analytics.v_owner_contacts", "no types column"),
            item("data:view:analytics.v_vet_specialty_counts", "vets only"),
            item("bi:measure:ClinicOperations/Visits by Month.Total Visits", "sums visit_count"),
            item("bi:measure:ClinicOperations/Visits by Month.Average Visits per Month", "visit_month and [Total Visits]"),
            item("bi:visual:ClinicOperations/Visit Trends/avgcard", "card on the average"),
            item("bi:table:ClinicOperations/Vet Specialties", "another view"),
        ],
    },
    {
        "id": "PA3", "system": "petclinic", "start": f"code:field:{PC}.model.Person.lastName",
        "question": "Which endpoints and pages break if I rename the owner's lastName field to surname?",
        "change": "Rename the Java property Person.lastName to surname (field, getter and setter); keep the "
                  "database column last_name with @Column(name = \"last_name\").",
        "assumption": "Owner and Vet both inherit the property; the database does not change.",
        "must": [
            item(m("model.Person", "getLastName"), "accessor of the property"), item(m("model.Person", "setLastName"), "accessor"),
            item(m("owner.OwnerRepository", "findByLastNameStartingWith"), "Spring Data derives the query from the property name"),
            item(m("owner.OwnerController", "processFindForm"), "getLastName(), rejectValue(\"lastName\"), addAttribute(\"lastName\")"),
            item(m("owner.Owner", "toString"), "getLastName()"),
            item("code:endpoint:GET /owners", "the lastName request parameter binds to the property"),
            item("code:endpoint:GET /vets", "serialises Vet: the JSON/XML field lastName is renamed"),
            item(tpl("owners/createOrUpdateOwnerForm.html"), "input for lastName"), item(tpl("owners/findOwners.html"), "th:field *{lastName}"),
            item(tpl("owners/ownerDetails.html"), "*{firstName + ' ' + lastName}"), item(tpl("owners/ownersList.html"), "owner.lastName"),
            item(tpl("pets/createOrUpdatePetForm.html"), "owner?.lastName"), item(tpl("pets/createOrUpdateVisitForm.html"), "owner?.lastName"),
            item(tpl("vets/vetList.html"), "vet.lastName"),
        ],
        "may": [
            item("data:table:owners", "mapping kept by @Column"), item("data:table:vets", "mapping kept by @Column"),
            item(f"code:class:{PC}.model.Person", "container"), item(f"code:class:{PC}.owner.Owner", "inherits the property"),
            item(f"code:class:{PC}.vet.Vet", "inherits the property"), item(f"code:class:{PC}.owner.OwnerRepository", "container"),
            item(f"code:class:{PC}.owner.OwnerController", "container"), item(f"code:class:{PC}.vet.Vets", "wraps Vet for /vets"),
            item(m("owner.OwnerController", "findPaginatedForOwnersLastName"), "passes the search text on"),
            item(m("vet.VetController", "showResourcesVetList"), "handler of /vets"),
            item("code:endpoint:GET /owners/{ownerId}", "renders ownerDetails"), item("code:endpoint:GET /owners/new", "owner form"),
            item("code:endpoint:POST /owners/new", "owner form"), item("code:endpoint:GET /owners/{ownerId}/edit", "owner form"),
            item("code:endpoint:POST /owners/{ownerId}/edit", "owner form"), item("code:endpoint:GET /owners/find", "find form"),
            item("code:endpoint:GET /vets.html", "renders vetList"),
            item("code:endpoint:GET /owners/{ownerId}/pets/new", "pet form shows the owner"), item("code:endpoint:POST /owners/{ownerId}/pets/new", "pet form"),
            item("code:endpoint:GET /owners/{ownerId}/pets/{petId}/edit", "pet form"), item("code:endpoint:POST /owners/{ownerId}/pets/{petId}/edit", "pet form"),
            item("code:endpoint:GET /owners/{ownerId}/pets/{petId}/visits/new", "visit form shows the owner"),
            item("code:endpoint:POST /owners/{ownerId}/pets/{petId}/visits/new", "visit form"),
            item("api:schema:petclinic-api/spring-petclinic/OwnerFields", "REST app's schema has lastName"),
            item("api:schema:petclinic-api/spring-petclinic/Owner", "REST app"), item("api:schema:petclinic-api/spring-petclinic/Vet", "REST app's schema has lastName"),
            item("api:schema:petclinic-api/spring-petclinic/VetFields", "REST app"),
        ],
        "must_not": [
            item(f("model.Person", "firstName"), "the other property"), item(m("model.Person", "getFirstName"), "other property"),
            item("data:view:analytics.v_owner_contacts", "reads the unchanged column"),
            item("data:view:analytics.v_vet_specialty_counts", "reads the unchanged column"),
            item("bi:table:ClinicOperations/Owner Contacts", "database side unchanged"),
            item("bi:table:ClinicOperations/Vet Specialties", "database side unchanged"),
        ],
    },
    {
        "id": "PA4", "system": "petclinic", "start": "data:column:analytics.v_visits_by_month.visit_count",
        "question": "If we rename visit_count in analytics.v_visits_by_month to visits, which Power BI measures and visuals break?",
        "change": "Rename the view's output column visit_count to visits.",
        "assumption": "The view's other columns stay.",
        "must": [
            item("bi:table:ClinicOperations/Visits by Month", "column visit_count, sourceColumn visit_count", "Visits by Month.tmdl"),
            item("bi:measure:ClinicOperations/Visits by Month.Total Visits", "SUM('Visits by Month'[visit_count])"),
            item("bi:measure:ClinicOperations/Visits by Month.Average Visits per Month", "AVERAGEX over [Total Visits]"),
            item("bi:visual:ClinicOperations/Visit Trends/visitsline", "plots Total Visits"),
            item("bi:visual:ClinicOperations/Visit Trends/avgcard", "card on Average Visits per Month"),
        ],
        "may": [
            item("bi:page:ClinicOperations/Visit Trends", "container"), item("bi:report:ClinicOperations", "container"),
            item("bi:model:ClinicOperations", "container"),
        ],
        "must_not": [
            item("data:table:visits", "upstream, not a dependent"), item("data:table:pets", "upstream"), item("data:table:types", "upstream"),
            item("bi:table:ClinicOperations/Pet Types", "related through pet_type only"),
            item("bi:table:ClinicOperations/Owner Contacts", "another view"),
            item("data:view:analytics.v_owner_contacts", "another view"),
            item(f"code:class:{PC}.owner.Visit", "the entity reads the visits table, not the view"),
        ],
    },
    {
        "id": "WA1", "system": WWI, "start": f"data:column:{WWI}.sales.customers.customername",
        "question": "What breaks if Sales.Customers.CustomerName is renamed in WideWorldImporters?",
        "change": "Rename the column Sales.Customers.CustomerName to CustomerFullName.",
        "assumption": "Only the column is renamed. GetCustomerUpdates returns it under the alias Customer, which "
                      "shields the ETL and the warehouse from the rename.",
        "must": [
            item(f"data:table:{WWI}.sales.customers_archive", "system-versioned history table: same columns"),
            item(f"data:procedure:{WWI}.application.configuration_applyfulltextindexing", "full-text index on the column; dynamic SQL selects it"),
            item(f"data:function:{WWI}.dataloadsimulation.getcustomercount", "WHERE [CustomerName] = @CustomerName"),
            item(f"data:procedure:{WWI}.dataloadsimulation.addcustomers", "INSERT Sales.Customers (..., CustomerName, ...)"),
            item(f"data:procedure:{WWI}.dataloadsimulation.deactivatetemporaltablesbeforedataload", "column list in dynamic SQL"),
            item(f"data:procedure:{WWI}.dataloadsimulation.recordinvoicedeliveries", "SELECT c.CustomerName"),
            item(f"data:procedure:{WWI}.integration.getcustomerupdates", "SELECT c.CustomerName, bt.CustomerName"),
            item(f"data:procedure:{WWI}.webapi.insertcustomersfromjson", "INSERT ... CustomerName"),
            item(f"data:procedure:{WWI}.webapi.updatecustomerfromjson", "SET CustomerName = ..."),
            item(f"data:view:{WWI}.webapi.customers", "c.CustomerName"), item(f"data:view:{WWI}.webapi.customertransactions", "c.CustomerName"),
            item(f"data:view:{WWI}.webapi.invoices", "c.CustomerName"), item(f"data:view:{WWI}.webapi.salesorders", "c.CustomerName"),
            item(f"data:view:{WWI}.webapi.specialdeals", "c.CustomerName"),
            item(f"data:procedure:{WWI}.website.searchforcustomers", "c.CustomerName"),
            item(f"data:procedure:{WWI}.website.searchforpeople", "COALESCE(c.CustomerName, ...)"),
            item(f"data:view:{WWI}.website.customers", "s.CustomerName"),
        ],
        "may": [
            item("etl:data_flow:wwi-etl/DailyETLMain/Load Customer Dimension/Extract Updated Customer Data to Staging", "values via the alias Customer"),
            item("etl:container:wwi-etl/DailyETLMain/Load Customer Dimension", "container"),
            item(f"data:table:{DW}.integration.customer_staging", "values via the alias"),
            item(f"data:procedure:{DW}.integration.migratestagedcustomerdata", "values via the alias"),
            item(f"data:table:{DW}.dimension.customer", "values via the alias"),
            item(f"data:procedure:{DW}.application.configuration_reseedetl", "writes Dimension.Customer"),
            item("bi:table:WWIDW-Sales/Query1", "shows Dimension.Customer.Customer"),
            item("bi:visual:WWIDW-Sales/Page 1/730d9ea53147968931a5", "Query1.Customer"), item("bi:visual:WWIDW-Sales/Page 1/1f95bbf604a44c9ea83e", "Query1.Customer"),
            item("bi:table:WWI-SalesOrders/Sales", "CustomerName from Website.SalesOrders, a view the project no longer has"),
            item("bi:table:WWI-SalesOrders/LastDaySales", "same, unresolvable source"),
            item("bi:visual:WWI-SalesOrders/Page 1/0241928f6700b301e50a", "LastDaySales.CustomerName"),
        ],
        "must_not": [
            item(f"data:procedure:{WWI}.dataloadsimulation.getrandombuyinggroupnotinuse", "a variable named @CustomerName, no column"),
            item(f"data:table:{WWI}.sales.orders", "references CustomerID"), item(f"data:table:{WWI}.sales.invoices", "references CustomerID"),
            item(f"data:table:{DW}.fact.sale", "Customer Key only"),
            item(f"data:table:{WWI}.purchasing.suppliers", "SupplierName"),
        ],
    },
    {
        "id": "WA2", "system": WWI, "start": f"data:column:{DW}.dimension.customer.customer",
        "question": "In the warehouse, what breaks if Dimension.Customer.[Customer] is renamed to [Customer Name]?",
        "change": "Rename the warehouse column Dimension.Customer.[Customer].",
        "assumption": "Facts join the dimension on [Customer Key], which stays.",
        "must": [
            item(f"data:procedure:{DW}.integration.migratestagedcustomerdata", "INSERT Dimension.Customer (..., Customer, ...)"),
            item(f"data:procedure:{DW}.application.configuration_reseedetl", "INSERT Dimension.Customer (..., [Customer], ...)"),
            item("bi:table:WWIDW-Sales/Query1", "native query SELECT Customer ... GROUP BY Customer"),
            item("bi:visual:WWIDW-Sales/Page 1/730d9ea53147968931a5", "map on Query1.Customer"),
            item("bi:visual:WWIDW-Sales/Page 1/1f95bbf604a44c9ea83e", "treemap on Query1.Customer"),
        ],
        "may": [
            item("bi:visual:WWIDW-Sales/Page 1/ae9faa85db80c50cea0b", "same table; fails only when the table refreshes"),
            item("bi:visual:WWIDW-Sales/Page 1/09f1fc0cc9ac5dd6d9a0", "same table"),
            item("bi:page:WWIDW-Sales/Page 1", "container"), item("bi:report:WWIDW-Sales", "container"), item("bi:model:WWIDW-Sales", "container"),
        ],
        "must_not": [
            item(f"data:table:{DW}.fact.sale", "FK on [Customer Key]"), item(f"data:table:{DW}.fact.order", "FK on [Customer Key]"),
            item(f"data:table:{DW}.fact.movement", "FK"), item(f"data:table:{DW}.fact.transaction", "FK"),
            item(f"data:procedure:{DW}.integration.migratestagedsaledata", "looks up [Customer Key]"),
            item(f"data:procedure:{DW}.integration.migratestagedorderdata", "looks up [Customer Key]"),
            item(f"data:procedure:{DW}.integration.migratestagedmovementdata", "looks up [Customer Key]"),
            item(f"data:procedure:{DW}.integration.migratestagedtransactiondata", "looks up [Customer Key]"),
            item(f"data:procedure:{DW}.application.configuration_populatelargesaletable", "FK constraints on [Customer Key]"),
            item(f"data:table:{DW}.integration.customer_staging", "upstream: feeds the dimension"),
            item("etl:data_flow:wwi-etl/DailyETLMain/Load Customer Dimension/Extract Updated Customer Data to Staging", "upstream"),
            item(f"data:table:{WWI}.sales.customers", "the OLTP source, upstream"),
            item("bi:visual:WWIDW-Sales/Page 1/1dabdab927d9270d0349", "a textbox"),
        ],
    },
    {
        "id": "WA3", "system": WWI, "start": f"data:procedure:{WWI}.integration.getcustomerupdates",
        "question": "If Integration.GetCustomerUpdates returns its Customer column under a new name, what in the ETL is affected?",
        "change": "Rename the result column Customer of the procedure Integration.GetCustomerUpdates.",
        "assumption": "The procedure's inputs and other columns stay.",
        "must": [
            item("etl:data_flow:wwi-etl/DailyETLMain/Load Customer Dimension/Extract Updated Customer Data to Staging",
                 "EXEC ... WITH RESULT SETS declares Customer and maps it to Customer_Staging"),
        ],
        "may": [
            item("etl:container:wwi-etl/DailyETLMain/Load Customer Dimension", "container"),
            item("etl:package:wwi-etl/DailyETLMain", "container"),
            item(f"data:table:{DW}.integration.customer_staging", "the data flow's destination (mapping breaks, not the table)"),
            item(f"data:procedure:{DW}.integration.migratestagedcustomerdata", "downstream of the staging table"),
            item(f"data:table:{DW}.dimension.customer", "downstream"),
            item("bi:table:WWIDW-Sales/Query1", "downstream"),
            item("bi:visual:WWIDW-Sales/Page 1/730d9ea53147968931a5", "downstream"), item("bi:visual:WWIDW-Sales/Page 1/1f95bbf604a44c9ea83e", "downstream"),
            item("etl:sql_task:wwi-etl/DailyETLMain/Load Customer Dimension/Migrate Staged Customer Data", "runs the migrate procedure"),
            item("etl:sql_task:wwi-etl/DailyETLMain/Load Customer Dimension/Truncate Customer_Staging", "clears the staging table"),
        ],
        "must_not": [
            item("etl:data_flow:wwi-etl/DailyETLMain/Load City Dimension/Extract Updated City Data to Staging", "another data flow"),
            item(f"data:procedure:{WWI}.integration.getcityupdates", "another procedure"),
            item(f"data:table:{WWI}.sales.customers", "upstream: the procedure reads it"),
            item(f"data:table:{DW}.fact.sale", "Customer Key only"),
        ],
    },
    {
        "id": "WA4", "system": WWI, "start": f"data:column:{DW}.fact.sale.total excluding tax",
        "question": "Which Power BI visuals and warehouse procedures are affected if Fact.Sale.[Total Excluding Tax] changes?",
        "change": "Rename the warehouse column Fact.Sale.[Total Excluding Tax].",
        "assumption": "Fact.Order and Fact.Transaction have columns of the same name, which stay.",
        "must": [
            item(f"data:procedure:{DW}.integration.migratestagedsaledata", "INSERT Fact.Sale (..., [Total Excluding Tax], ...)"),
            item(f"data:procedure:{DW}.application.configuration_populatelargesaletable", "copies Fact.Sale rows by column list"),
            item("bi:table:WWIDW-Sales/Query1", "SUM([Total Excluding Tax])"),
            item("bi:visual:WWIDW-Sales/Page 1/ae9faa85db80c50cea0b", "line chart on Total Excluding Tax"),
            item("bi:visual:WWIDW-Sales/Page 1/09f1fc0cc9ac5dd6d9a0", "ribbon chart"),
            item("bi:visual:WWIDW-Sales/Page 1/730d9ea53147968931a5", "map"), item("bi:visual:WWIDW-Sales/Page 1/1f95bbf604a44c9ea83e", "treemap"),
        ],
        "may": [
            item("bi:page:WWIDW-Sales/Page 1", "container"), item("bi:report:WWIDW-Sales", "container"), item("bi:model:WWIDW-Sales", "container"),
        ],
        "must_not": [
            item(f"data:table:{DW}.integration.sale_staging", "upstream: feeds the fact"),
            item(f"data:procedure:{WWI}.integration.getsaleupdates", "upstream"),
            item("etl:data_flow:wwi-etl/DailyETLMain/Load Sale Fact/Extract Updated Sale Data to Staging", "upstream"),
            item(f"data:table:{DW}.fact.order", "a column of the same name in another table"),
            item(f"data:procedure:{DW}.integration.migratestagedorderdata", "Fact.Order"),
            item(f"data:table:{DW}.fact.transaction", "same name, another table"),
            item(f"data:procedure:{DW}.integration.migratestagedtransactiondata", "Fact.Transaction"),
            item("bi:visual:WWIDW-Sales/Page 1/1dabdab927d9270d0349", "a textbox"),
        ],
    },
]

if __name__ == "__main__":
    OUT.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in CASES), encoding="utf-8", newline="\n")
    print(f"{len(CASES)} cases written to {OUT}")
