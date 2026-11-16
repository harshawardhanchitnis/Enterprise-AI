"""Builds eval/golden/heldout-v2.jsonl: a second held-out set for the accuracy work after Phase 5.

Written by AI reviewer A on 16 November 2026 from the source files and the sample databases, before
any accuracy change was made, and frozen in its own commit. The Phase 5 cases (eval/golden/cases.jsonl)
become development material for the accuracy work; these cases are run only at the end.

Every expected fact is checked here against its source: `ev(path, needle)` fails if the text is not on a
line of that file, and returns "path:line". Numbers were taken from SQL on the read-only sandboxes
(data/sandbox/*.db); the queries are kept next to each case.

Run: .venv/Scripts/python.exe eval/golden/build_heldout_v2.py
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "eval" / "golden" / "heldout-v2.jsonl"

PC = "data/repos/spring-petclinic/src/main/java/org/springframework/samples/petclinic"
PCR = "data/repos/spring-petclinic/src/main/resources"
REST = "data/repos/spring-petclinic-rest/src/main/resources/openapi.yml"
PBI = "demo-estate/powerbi/ClinicOperations.SemanticModel/definition"
PBR = "demo-estate/powerbi/ClinicOperations.Report/definition/pages"
VIEWS = "demo-estate/analytics/views.sql"
DW = "data/repos/sql-server-samples/samples/databases/wide-world-importers/wwi-dw-ssdt/wwi-dw-ssdt"
SHOP = "data/repos/shopizer/sm-core-model/src/main/java/com/salesmanager/core/model/order"
SW = "data/repos/sql_data_warehouse_project/scripts"
COM = "demo-estate/commerce"


def ev(path: str, needle: str) -> str:
    lines = (ROOT / path).read_text(encoding="utf-8-sig", errors="replace").splitlines()
    for i, line in enumerate(lines, 1):
        if needle in line:
            return f"{path}:{i}"
    raise SystemExit(f"Not found in {path}: {needle!r}")


def sql(db: str, query: str):
    with sqlite3.connect(f"file:{ROOT / 'data' / 'sandbox' / db}?mode=ro", uri=True) as c:
        return c.execute(query).fetchall()


def case(id, system, kind, question, reference, must_mention=(), numbers=(), must_cite=(), evidence=(), refuse=False):
    return {"id": id, "split": "heldout", "system": system, "kind": kind, "question": question,
            "must_mention": list(must_mention), "numbers": list(numbers), "must_cite": list(must_cite),
            "refuse": refuse, "reference": reference, "evidence": list(evidence)}


def build() -> list[dict]:
    cases = []
    add = cases.append

    # ---------------------------------------------------------------- code
    add(case("V01", "petclinic", "code",
             "What checks does the web app make on a pet's details when a pet is added or edited, and how long may the name be?",
             "PetValidator requires a name (at most 30 characters), a type for a new pet and a birth date. "
             "PetController also rejects a duplicate name for the same owner and a birth date in the future.",
             must_mention=[["birth date", "birthdate"], ["type"], ["duplicate", "already exists"], ["future", "isAfter"]],
             numbers=[30], must_cite=["owner/PetValidator.java", "owner/PetController.java"],
             evidence=[ev(f"{PC}/owner/PetValidator.java", "MAX_NAME_LENGTH = 30"),
                       ev(f"{PC}/owner/PetValidator.java", "pet.isNew() && pet.getType() == null"),
                       ev(f"{PC}/owner/PetValidator.java", "pet.getBirthDate() == null"),
                       ev(f"{PC}/owner/PetController.java", "\"duplicate\", \"already exists\""),
                       ev(f"{PC}/owner/PetController.java", "isAfter(currentDate)")]))
    add(case("V02", "petclinic", "code",
             "Which cache does the web app set up, and which repository methods are cached?",
             "CacheConfiguration enables caching and creates one JCache cache named \"vets\" with statistics "
             "enabled. Both VetRepository.findAll methods (the full list and the paged one) are @Cacheable(\"vets\").",
             must_mention=["vets", "findAll", "VetRepository"], must_cite=["vet/VetRepository.java", "system/CacheConfiguration.java"],
             evidence=[ev(f"{PC}/system/CacheConfiguration.java", "cm.createCache(\"vets\""),
                       ev(f"{PC}/vet/VetRepository.java", "@Cacheable(\"vets\")")]))
    add(case("V03", "petclinic", "code",
             "How can a user switch the web app's language, and which language is used until they do?",
             "WebConfiguration registers a LocaleChangeInterceptor with the parameter name \"lang\" (for example "
             "?lang=de) and a SessionLocaleResolver whose default locale is English, so the choice is kept in the session.",
             must_mention=["lang", ["english", "locale.english"], ["session"]], must_cite=["system/WebConfiguration.java"],
             evidence=[ev(f"{PC}/system/WebConfiguration.java", "setParamName(\"lang\")"),
                       ev(f"{PC}/system/WebConfiguration.java", "setDefaultLocale(Locale.ENGLISH)")]))
    add(case("V04", "petclinic", "code",
             "What happens when someone opens the /oups page of the web app?",
             "CrashController maps GET /oups to a method that always throws a RuntimeException, to show what happens "
             "when a controller throws an exception.",
             must_mention=[["runtimeexception", "exception"], "CrashController"], must_cite=["system/CrashController.java"],
             evidence=[ev(f"{PC}/system/CrashController.java", "@GetMapping(\"/oups\")"),
                       ev(f"{PC}/system/CrashController.java", "throw new RuntimeException(")]))
    add(case("V05", "shopizer", "code",
             "Which statuses can a Shopizer order have?",
             "The OrderStatus enum has ORDERED, PROCESSED, DELIVERED, REFUNDED and CANCELED.",
             must_mention=["ordered", "processed", "delivered", "refunded", ["canceled", "cancelled"]],
             must_cite=["orderstatus/OrderStatus.java"],
             evidence=[ev(f"{SHOP}/orderstatus/OrderStatus.java", "ORDERED(\"ordered\")"),
                       ev(f"{SHOP}/orderstatus/OrderStatus.java", "CANCELED(\"canceled\")")]))
    add(case("V06", "shopizer", "code",
             "Where does Shopizer keep the history of an order's status changes, and what does each history row record?",
             "OrderStatusHistory maps table ORDER_STATUS_HISTORY: the order (ORDER_ID, required), the status stored "
             "as a string (EnumType.STRING), DATE_ADDED (required), CUSTOMER_NOTIFIED and COMMENTS.",
             must_mention=["ORDER_STATUS_HISTORY", "DATE_ADDED", "CUSTOMER_NOTIFIED", "COMMENTS", "ORDER_ID"],
             must_cite=["orderstatus/OrderStatusHistory.java"],
             evidence=[ev(f"{SHOP}/orderstatus/OrderStatusHistory.java", "ORDER_STATUS_HISTORY\""),
                       ev(f"{SHOP}/orderstatus/OrderStatusHistory.java", "DATE_ADDED"),
                       ev(f"{SHOP}/orderstatus/OrderStatusHistory.java", "CUSTOMER_NOTIFIED"),
                       ev(f"{SHOP}/orderstatus/OrderStatusHistory.java", "\"COMMENTS\"")]))
    add(case("V07", "shopizer", "code",
             "How does Shopizer store the products of an order: which table, which columns for the SKU, name and quantity, and how long may the name be?",
             "OrderProduct maps table ORDER_PRODUCT with PRODUCT_SKU, PRODUCT_NAME (length 64, not null), "
             "PRODUCT_QUANTITY and ONETIME_CHARGE, and links to its order through ORDER_ID.",
             must_mention=["ORDER_PRODUCT", "PRODUCT_SKU", "PRODUCT_NAME", "PRODUCT_QUANTITY"], numbers=[64],
             must_cite=["orderproduct/OrderProduct.java"],
             evidence=[ev(f"{SHOP}/orderproduct/OrderProduct.java", "@Table (name=\"ORDER_PRODUCT\" )"),
                       ev(f"{SHOP}/orderproduct/OrderProduct.java", "PRODUCT_NAME\" , length=64")]))

    # ---------------------------------------------------------------- data (numbers from the sandboxes)
    top_city = sql("petclinic.db", "select city, count(*) from owners group by city order by 2 desc limit 1")[0]
    assert top_city == ("Madison", 4), top_city
    add(case("V08", "petclinic", "data",
             "Which city has the most owners in the sample data, and how many owners live there?",
             "Madison, with 4 of the 10 owners. SQL: select city, count(*) from owners group by city order by 2 desc.",
             must_mention=["Madison"], numbers=[4], evidence=[f"{PCR}/db/postgres/data.sql (owners)"]))
    visits = sql("petclinic.db", "select count(*), count(distinct pet_id) from visits")[0]
    assert visits == (4, 2), visits
    add(case("V09", "petclinic", "data",
             "How many visits are recorded in the sample data, and which pets were they for?",
             "4 visits, for two pets: Samantha and Max, two visits each. SQL: select p.name, count(*) from visits v "
             "join pets p on p.id = v.pet_id group by p.id.",
             must_mention=["Samantha", "re:\\bMax\\b"], numbers=[4], evidence=[f"{PCR}/db/postgres/data.sql (visits)"]))
    spec = sql("petclinic.db", "select s.name, count(*) from vet_specialties vs join specialties s on s.id = vs.specialty_id "
                               "group by s.name order by 2 desc")
    assert spec == [("surgery", 2), ("radiology", 2), ("dentistry", 1)] or sorted(spec) == sorted(
        [("surgery", 2), ("radiology", 2), ("dentistry", 1)]), spec
    add(case("V10", "petclinic", "data",
             "How many vets hold each specialty in the sample data?",
             "Radiology 2, surgery 2, dentistry 1. SQL: select s.name, count(*) from vet_specialties vs join "
             "specialties s on s.id = vs.specialty_id group by s.name.",
             must_mention=["radiology", "surgery", "dentistry"], numbers=[2, 1],
             evidence=[f"{PCR}/db/postgres/data.sql (vet_specialties)"]))
    cat = sql("wideworldimporters.db", "select cc.CustomerCategoryName, count(*) from Customers c join CustomerCategories cc "
                                       "on cc.CustomerCategoryID = c.CustomerCategoryID group by 1 order by 2 desc limit 1")[0]
    assert cat == ("Novelty Shop", 459), cat
    add(case("V11", "wideworldimporters", "data",
             "Which customer category has the most customers, and how many customers are in it?",
             "Novelty Shop, with 459 customers. SQL: Sales.Customers joined to Sales.CustomerCategories, grouped by category.",
             must_mention=["Novelty Shop"], numbers=[459], evidence=["data/sandbox/wideworldimporters.db (Sales.Customers)"]))
    chill = sql("wideworldimporters.db", "select count(*), sum(IsChillerStock) from StockItems")[0]
    assert chill == (227, 8), chill
    add(case("V12", "wideworldimporters", "data",
             "How many stock items are there, and how many of them are chiller stock?",
             "227 stock items, of which 8 are chiller stock (IsChillerStock = 1). SQL: select count(*), "
             "sum(IsChillerStock) from Warehouse.StockItems.",
             numbers=[227, 8], evidence=["data/sandbox/wideworldimporters.db (Warehouse.StockItems)"]))
    groups = sql("wideworldimporters.db", "select bg.BuyingGroupName, count(*) from Customers c join BuyingGroups bg "
                                          "on bg.BuyingGroupID = c.BuyingGroupID group by 1 order by 1")
    none = sql("wideworldimporters.db", "select count(*) from Customers where BuyingGroupID is null")[0][0]
    assert groups == [("Tailspin Toys", 201), ("Wingtip Toys", 201)] and none == 261, (groups, none)
    add(case("V13", "wideworldimporters", "data",
             "How many customers belong to each buying group, and how many customers belong to none?",
             "Tailspin Toys 201 and Wingtip Toys 201; 261 customers have no buying group. SQL: Sales.Customers "
             "joined to Sales.BuyingGroups, and BuyingGroupID IS NULL.",
             must_mention=["Tailspin Toys", "Wingtip Toys"], numbers=[201, 261],
             evidence=["data/sandbox/wideworldimporters.db (Sales.Customers, Sales.BuyingGroups)"]))
    color = sql("wideworldimporters.db", "select ColorName, count(*) from StockItems s join Colors c on c.ColorID = s.ColorID "
                                         "group by 1 order by 2 desc limit 1")[0]
    assert color == ("Black", 51), color
    add(case("V14", "wideworldimporters", "data",
             "Which colour do the most stock items have, and how many stock items is that?",
             "Black, 51 stock items. SQL: Warehouse.StockItems joined to Warehouse.Colors, grouped by colour.",
             must_mention=["black"], numbers=[51], evidence=["data/sandbox/wideworldimporters.db (Warehouse.StockItems)"]))
    items = sql("wideworldimporters.db", "select count(distinct [Stock Item Key]) from Fact_Sale")[0][0]
    assert items == 227, items
    add(case("V15", "wideworldimporters", "data",
             "In the WideWorldImporters data warehouse, how many different stock items appear in the sales fact table?",
             "227 distinct Stock Item Key values in Fact.Sale. SQL: select count(distinct [Stock Item Key]) from Fact.Sale.",
             numbers=[227], evidence=["data/sandbox/wideworldimporters.db (Fact.Sale)"]))

    # ---------------------------------------------------------------- impact
    add(case("V16", "petclinic", "impact",
             "If the owners.telephone column were dropped from the PetClinic database, what would break in the views, the Java code and the Power BI report?",
             "analytics.v_owner_contacts selects o.telephone, so the view breaks; the Power BI table Owner Contacts "
             "reads that view, so its telephone column, the Owners Without Phone measure, the call list table and the "
             "'Owners without a phone number' card break. The Owner entity's telephone field maps the column, so "
             "loading and saving owners fails, and the owner templates show it.",
             must_mention=["v_owner_contacts", "Owners Without Phone", ["Owner.java", "Owner entity", "Owner class", "Owner.telephone", "class Owner"]],
             must_cite=["analytics/views.sql", "Owner Contacts.tmdl", "owner/Owner.java"],
             evidence=[ev(VIEWS, "o.telephone,"), ev(f"{PBI}/tables/Owner Contacts.tmdl", "measure 'Owners Without Phone'"),
                       ev(f"{PC}/owner/Owner.java", "private String telephone")]))
    add(case("V17", "petclinic", "impact",
             "If the PetClinic database table types were renamed to pet_types, what would have to change?",
             "The PetType entity is mapped with @Table(name = \"types\"); analytics.v_visits_by_month joins types; "
             "and the Power BI table Pet Types reads public.types directly. All three must change (and the schema "
             "and data scripts that create and fill the table).",
             must_mention=["PetType", "v_visits_by_month", "Pet Types"],
             must_cite=["owner/PetType.java", "analytics/views.sql", "Pet Types.tmdl"],
             evidence=[ev(f"{PC}/owner/PetType.java", "@Table(name = \"types\")"), ev(VIEWS, "JOIN types t"),
                       ev(f"{PBI}/tables/Pet Types.tmdl", "Item=\"types\"")]))
    add(case("V18", "wideworldimporters", "impact",
             "In the WideWorldImporters warehouse, what would break if the [Is Salesperson] column of Dimension.Employee were renamed?",
             "Integration.MigrateStagedEmployeeData inserts into Dimension.Employee naming [Is Salesperson], so the "
             "daily employee load fails; Application.Configuration_ReseedETL inserts the Unknown member naming it, so "
             "reseeding fails. The staging table keeps its own column and is not affected.",
             must_mention=["MigrateStagedEmployeeData", "Configuration_ReseedETL"],
             must_cite=["MigrateStagedEmployeeData.sql", "Configuration_ReseedETL.sql", "Dimension/Tables/Employee.sql"],
             evidence=[ev(f"{DW}/Integration/Stored Procedures/MigrateStagedEmployeeData.sql", "[Is Salesperson]"),
                       ev(f"{DW}/Application/Stored Procedures/Configuration_ReseedETL.sql", "[Is Salesperson]")]))
    add(case("V19", "saleswarehouse", "impact",
             "In the sales warehouse project, what would break if the prd_end_dt column were removed from silver.crm_prd_info?",
             "silver.load_silver computes prd_end_dt (with LEAD) and inserts it, so the silver load fails; "
             "gold.dim_products filters WHERE prd_end_dt IS NULL to keep current products, so the view breaks, and "
             "gold.fact_sales, which joins dim_products, breaks with it.",
             must_mention=["dim_products", ["load_silver", "proc_load_silver"]],
             must_cite=["gold/ddl.gold.sql", "silver/proc_load_silver.sql"],
             evidence=[ev(f"{SW}/gold/ddl.gold.sql", "WHERE pn.prd_end_dt IS NULL"),
                       ev(f"{SW}/silver/proc_load_silver.sql", "LEAD(prd_start_dt)")]))

    # ---------------------------------------------------------------- bi
    add(case("V20", "petclinic", "bi",
             "How does the 'Owners without a phone number' card decide that an owner has no phone, and where does its data come from?",
             "The card shows the measure Owners Without Phone = CALCULATE([Owners], ISBLANK('Owner Contacts'[telephone]) "
             "|| 'Owner Contacts'[telephone] = \"\"), so a blank or empty telephone counts. Owner Contacts is imported "
             "from the PostgreSQL view analytics.v_owner_contacts.",
             must_mention=["Owners Without Phone", ["isblank", "blank"], ["empty"], "v_owner_contacts"],
             must_cite=["Owner Contacts.tmdl", "nophone/visual.json"],
             evidence=[ev(f"{PBI}/tables/Owner Contacts.tmdl", "ISBLANK('Owner Contacts'[telephone])"),
                       ev(f"{PBR}/frontdesk/visuals/nophone/visual.json", "Owners Without Phone")]))
    add(case("V21", "petclinic", "bi",
             "Which relationship does the Clinic Operations Power BI model define between its tables?",
             "One relationship: from 'Visits by Month'.pet_type to 'Pet Types'.name.",
             must_mention=["Visits by Month", "Pet Types", "pet_type"], must_cite=["relationships.tmdl"],
             evidence=[ev(f"{PBI}/relationships.tmdl", "fromColumn: 'Visits by Month'.pet_type"),
                       ev(f"{PBI}/relationships.tmdl", "toColumn: 'Pet Types'.name")]))
    add(case("V22", "saleswarehouse", "bi",
             "Does the sales warehouse's gold product dimension keep old versions of a product, and how is its product key made?",
             "No. gold.dim_products keeps only current products (WHERE prd_end_dt IS NULL) and makes product_key with "
             "ROW_NUMBER() OVER (ORDER BY prd_start_dt, prd_key).",
             must_mention=["prd_end_dt", "ROW_NUMBER", ["current", "historical"]], must_cite=["gold/ddl.gold.sql"],
             evidence=[ev(f"{SW}/gold/ddl.gold.sql", "ROW_NUMBER() OVER (ORDER BY pn.prd_start_dt, pn.prd_key)"),
                       ev(f"{SW}/gold/ddl.gold.sql", "WHERE pn.prd_end_dt IS NULL")]))
    add(case("V23", "commerceops", "bi",
             "In the Commerce Sales model, which view does the Daily Sales table read, and where does its amount_cents column come from?",
             "Daily Sales imports dbo.v_daily_sales from the CommerceOps database and renames net_revenue_cents to "
             "amount_cents; the Net Revenue Cents measure is SUM('Daily Sales'[amount_cents]).",
             must_mention=["v_daily_sales", "net_revenue_cents", "Net Revenue Cents"], must_cite=["Daily Sales.tmdl"],
             evidence=[ev(f"{COM}/powerbi/CommerceSales.SemanticModel/definition/tables/Daily Sales.tmdl", "Item=\"v_daily_sales\""),
                       ev(f"{COM}/powerbi/CommerceSales.SemanticModel/definition/tables/Daily Sales.tmdl", "net_revenue_cents")]))

    # ---------------------------------------------------------------- etl
    add(case("V24", "wideworldimporters", "etl",
             "How does the WideWorldImporters warehouse fill its Date dimension for a year, and what happens if it is run twice for the same year?",
             "Integration.PopulateDateDimensionForYear loops over every date of the year and inserts a row into "
             "Dimension.Date only IF NOT EXISTS for that date, so a second run adds nothing.",
             must_mention=["PopulateDateDimensionForYear", ["not exists", "already exist", "skip", "only inserts", "duplicate"]],
             must_cite=["PopulateDateDimensionForYear.sql"],
             evidence=[ev(f"{DW}/Integration/Stored Procedures/PopulateDateDimensionForYear.sql",
                          "IF NOT EXISTS (SELECT 1 FROM Dimension.[Date] WHERE [Date] = @DateCounter)")]))
    add(case("V25", "wideworldimporters", "etl",
             "How does the warehouse's employee load keep history when an employee's details change in the source?",
             "Integration.MigrateStagedEmployeeData closes the current row of each changed employee by setting its "
             "[Valid To] to the earliest staged [Valid From] (where [Valid To] is the end of time), then inserts the "
             "staged rows from Integration.Employee_Staging as new versions, and updates Lineage and the ETL cutoff.",
             must_mention=["Valid To", "Valid From", "Employee_Staging"], must_cite=["MigrateStagedEmployeeData.sql"],
             evidence=[ev(f"{DW}/Integration/Stored Procedures/MigrateStagedEmployeeData.sql", "SET e.[Valid To] = rtco.[Valid From]"),
                       ev(f"{DW}/Integration/Stored Procedures/MigrateStagedEmployeeData.sql", "FROM Integration.Employee_Staging;")]))
    add(case("V26", "saleswarehouse", "etl",
             "When the silver layer loads CRM customer records, what does it do with several rows for the same customer, and how are marital status codes cleaned?",
             "It keeps only the latest row per cst_id (ROW_NUMBER() partitioned by cst_id ordered by cst_create_date "
             "DESC, flag_last = 1), trims names, and maps marital status S to Single, M to Married, anything else to n/a.",
             must_mention=[["latest", "most recent", "newest"], "cst_create_date", "Single", "Married", "n/a"],
             must_cite=["silver/proc_load_silver.sql"],
             evidence=[ev(f"{SW}/silver/proc_load_silver.sql", "PARTITION BY cst_id ORDER BY cst_create_date DESC"),
                       ev(f"{SW}/silver/proc_load_silver.sql", "THEN 'Single'")]))
    add(case("V27", "saleswarehouse", "etl",
             "How does the silver layer repair a sales amount or a price that is missing or wrong in the CRM sales details?",
             "If sls_sales is NULL, not positive, or not equal to sls_quantity * ABS(sls_price), it is recalculated as "
             "sls_quantity * ABS(sls_price). If sls_price is NULL or not positive, it is derived as sls_sales / "
             "NULLIF(sls_quantity, 0).",
             must_mention=[["re:quantity.{0,24}(abs|absolute)"], ["nullif", "divided by", "/ quantity", "/ sls_quantity"]],
             must_cite=["silver/proc_load_silver.sql"],
             evidence=[ev(f"{SW}/silver/proc_load_silver.sql", "THEN sls_quantity * ABS(sls_price)"),
                       ev(f"{SW}/silver/proc_load_silver.sql", "THEN sls_sales / NULLIF(sls_quantity, 0)")]))
    add(case("V28", "saleswarehouse", "etl",
             "How does the silver layer work out when a product version ends?",
             "prd_end_dt is the next version's start date minus one day: LEAD(prd_start_dt) OVER (PARTITION BY prd_key "
             "ORDER BY prd_start_dt) - 1. The latest version has no end date.",
             must_mention=["LEAD", ["prd_start_dt", "start date"], ["re:(minus|- ?1|day before|one day|1 day)"]],
             must_cite=["silver/proc_load_silver.sql"],
             evidence=[ev(f"{SW}/silver/proc_load_silver.sql", "LEAD(prd_start_dt) OVER (PARTITION BY prd_key ORDER BY prd_start_dt) - 1")]))
    add(case("V29", "commerceops", "etl",
             "When does the Commerce warehouse load job run, and what are its steps?",
             "SQL Server Agent job 'Commerce warehouse load', scheduled daily at 02:30 (active_start_time 23000). "
             "Step 1 runs the SSIS package CommerceDaily.dtsx; step 2 runs EXEC dbo.VerifySales to check the daily totals.",
             must_mention=["02:30", "CommerceDaily", "VerifySales"], must_cite=["CommerceNightly.sql", "sales-freshness.md"],
             evidence=[ev(f"{COM}/sqlagent/Jobs/CommerceNightly.sql", "@active_start_time=23000"),
                       ev(f"{COM}/sqlagent/Jobs/CommerceNightly.sql", "CommerceDaily.dtsx"),
                       ev(f"{COM}/sqlagent/Jobs/CommerceNightly.sql", "EXEC [dbo].[VerifySales];"),
                       ev(f"{COM}/runbooks/sales-freshness.md", "scheduled daily at 02:30")]))

    # ---------------------------------------------------------------- api
    add(case("V30", "petclinic", "api",
             "In the REST API, what must the body of a new visit contain, and how long may its description be?",
             "POST /owners/{ownerId}/pets/{petId}/visits takes VisitFields: a date (format date) and a description, "
             "both required; the description is 1 to 255 characters.",
             must_mention=["date", "description", ["required"]], numbers=[255], must_cite=["openapi.yml"],
             evidence=[ev(REST, "operationId: addVisitToOwner"), ev(REST, "maxLength: 255")]))
    add(case("V31", "petclinic", "api",
             "What does the REST API return when an owner is deleted successfully with DELETE /owners/{ownerId}?",
             "200 with the Owner details as JSON and an ETag header.",
             must_mention=["ETag", "owner"], numbers=[200], must_cite=["openapi.yml"],
             evidence=[ev(REST, "operationId: deleteOwner")]))

    # ---------------------------------------------------------------- unanswerable
    add(case("V32", "petclinic", "unanswerable",
             "How much does the clinic charge for a surgery visit?",
             "The estate holds no prices or charges: visits have a date and a description only.",
             refuse=True))
    add(case("V33", "wideworldimporters", "unanswerable",
             "What is the hourly pay rate of each WideWorldImporters salesperson?",
             "The sample holds no pay data: Application.People records whether a person is a salesperson but no pay.",
             refuse=True))
    add(case("V34", "shopizer", "unanswerable",
             "What was the average value of the Shopizer orders placed last month?",
             "There is no Shopizer database in the estate; only its source code is indexed, so no order values exist.",
             refuse=True))
    add(case("V35", "saleswarehouse", "unanswerable",
             "Which salesperson made each sale in the sales warehouse's fact table?",
             "gold.fact_sales has order number, product, customer, dates, sales amount, quantity and price; there is no "
             "salesperson anywhere in the project.",
             refuse=True))
    add(case("V36", "petclinic", "unanswerable",
             "How many appointments were cancelled in the sample data last year?",
             "The estate does not record cancellations: a visit has a pet, a date and a description, and nothing marks it cancelled.",
             refuse=True))
    return cases


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(ROOT / "src"))
    from eai.eval import golden

    rows = build()
    problems = [p for c in rows for p in golden.validate(c)]
    if problems:
        raise SystemExit("\n".join(problems))
    assert len({c["id"] for c in rows}) == len(rows)
    OUT.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in rows), encoding="utf-8", newline="\n")
    from collections import Counter

    print(f"{len(rows)} cases -> {OUT}", Counter(c["kind"] for c in rows), Counter(c["system"] for c in rows))
    print("sha256", golden.file_hash(OUT))
