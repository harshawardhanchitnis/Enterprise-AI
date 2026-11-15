"""Writes eval/sources/cases.jsonl: the cases for the sources added after the golden set was frozen
(Shopizer's orders feature; the Data Warehouse and Analytics Project). The golden set itself
(eval/golden/cases.jsonl) is frozen and is not changed.

Every expected fact was read from the source files at the pinned commits before the assistant was run on
the question; `evidence` gives the file and line. Paths are relative to each fetched repository.

Splits:
  dev      the questions used while the connectors and the graph were being fixed for these sources
           (the two examples the owner gave, and two more). Tuning on them is allowed.
  heldout  written from the source only and never used for tuning; run once the work is finished.

The verified warehouse numbers (WideWorldImportersDW) are a separate file, built from reference SQL on
the sandbox: see build_warehouse_cases.py.

Usage: python eval/sources/build_cases.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

API = "sm-shop/src/main/java/com/salesmanager/shop/store/api/v1/order/OrderApi.java"
FACADE = "sm-shop/src/main/java/com/salesmanager/shop/store/controller/order/facade/OrderFacadeImpl.java"
SERVICE = "sm-core/src/main/java/com/salesmanager/core/business/services/order/OrderServiceImpl.java"
REPO = "sm-core/src/main/java/com/salesmanager/core/business/repositories/order/OrderRepositoryImpl.java"
ENTITY = "sm-core-model/src/main/java/com/salesmanager/core/model/order/Order.java"
GOLD, SILVER, BRONZE = "gold/ddl.gold.sql", "silver/proc_load_silver.sql", "bronze/ddl_bronze.sql"
PBIX = "Power Bi dashboard datawarehouse.pbix"

CASES = [
    # ------------------------------------------------------------------ Java tracing (Shopizer)
    {"id": "S01", "split": "dev", "system": "shopizer", "kind": "code",
     "question": "Which API endpoint lists a customer's orders, and which Java methods does it call?",
     "must_mention": [["/auth/orders", "/private/orders/customers/{id}"], "OrderApi",
                      "getReadableOrderList", ["OrderFacadeImpl", "OrderFacade"], "listByStore",
                      ["OrderServiceImpl", "OrderService"], ["OrderRepositoryImpl", "OrderRepository"]],
     "numbers": [], "must_cite": ["OrderApi.java"], "refuse": False,
     "reference": "Two endpoints of OrderApi list a customer's orders: GET /api/v1/auth/orders (the signed-in "
                  "customer; OrderApi.list(page, count, ...)) and GET /api/v1/private/orders/customers/{id} (an "
                  "administrator, by customer ID; OrderApi.list(id, start, count, ...)). Each looks the customer up "
                  "(customerService.getByNick or getById), then calls OrderFacade.getReadableOrderList(store, "
                  "customer, start, count, language), implemented by OrderFacadeImpl (@Service(\"orderFacade\")). "
                  "That sets the customer ID on an OrderCriteria and calls its private overload "
                  "getReadableOrderList(criteria, store, language), which calls OrderService.listByStore "
                  "(OrderServiceImpl), which calls OrderRepository.listByStore (declared in OrderRepositoryCustom, "
                  "implemented by OrderRepositoryImpl: a JPQL query on the Order entity filtered by o.customerId). "
                  "The result is turned into readable orders by populateOrderList.",
     "evidence": [f"{API}:112", f"{API}:141", f"{API}:165", f"{API}:195", f"{FACADE}:923", f"{FACADE}:1064",
                  f"{SERVICE}:557", f"{REPO}:71"]},
    {"id": "S02", "split": "dev", "system": "shopizer", "kind": "code",
     "question": "What does GET /api/v1/auth/orders/{id} return when the order belongs to another customer?",
     "must_mention": ["404", ["getOrder", "OrderApi"], ["getReadableOrder", "customer"]],
     "numbers": [], "must_cite": ["OrderApi.java"], "refuse": False,
     "reference": "OrderApi.getOrder finds the signed-in customer (customerService.getByNick; 401 if there is "
                  "none), loads the order with orderFacade.getReadableOrder(id, store, language), and sends 404 "
                  "(\"Order is null for customer ...\") when the order's customer ID differs from the signed-in "
                  "customer's. It also sends 404 when the order does not exist or has no customer.",
     "evidence": [f"{API}:292", f"{API}:302", f"{API}:309", f"{API}:323"]},
    {"id": "S03", "split": "heldout", "system": "shopizer", "kind": "code",
     "question": "Which endpoint changes an order's status, and which methods carry the change out?",
     "must_mention": ["/private/orders/{id}/status", "updateOrderStatus", ["OrderFacadeImpl", "OrderFacade"],
                      "addOrderStatusHistory", ["OrderStatusHistory", "history"]],
     "numbers": [], "must_cite": ["OrderApi.java"], "refuse": False,
     "reference": "PUT /api/v1/private/orders/{id}/status, handled by OrderApi.updateOrderStatus. It authorises the "
                  "user (super admin, admin, order admin or retail admin), loads the order with "
                  "orderService.getOrder (412 if not found), and calls OrderFacade.updateOrderStatus(order, status, "
                  "store). OrderFacadeImpl.updateOrderStatus returns at once if the status is unchanged; otherwise "
                  "it sets the new status, builds an OrderStatusHistory entry and calls "
                  "OrderService.addOrderStatusHistory, which adds the entry to the order's history and updates "
                  "the order (OrderServiceImpl).",
     "evidence": [f"{API}:494", f"{API}:517", f"{FACADE}:1625", f"{FACADE}:1642", f"{SERVICE}:110"]},
    {"id": "S04", "split": "heldout", "system": "shopizer", "kind": "code",
     "question": "Which database table and column does Shopizer use to find one customer's orders, and where is "
                 "that query built?",
     "must_mention": ["ORDERS", "CUSTOMER_ID", ["OrderRepositoryImpl", "listByStore"], ["customerId", "o.customerId"]],
     "numbers": [], "must_cite": ["Order.java", "OrderRepositoryImpl.java"], "refuse": False,
     "reference": "The Order entity is mapped to the table ORDERS (@Table(name=\"ORDERS\")), and its customerId field "
                  "to the column CUSTOMER_ID. OrderRepositoryImpl.listByStore builds the JPQL query "
                  "(\"select o from Order as o left join fetch ...\") and adds \" and o.customerId =:cid\" when the "
                  "criteria carry a customer ID. The fetched files hold no SQL schema: the table is known only from "
                  "the entity's annotations.",
     "evidence": [f"{ENTITY}:45", f"{ENTITY}:70", f"{REPO}:45", f"{REPO}:71"]},
    {"id": "S05", "split": "heldout", "system": "shopizer", "kind": "unanswerable",
     "question": "Which SQL script creates Shopizer's ORDERS table, and what indexes does it define?",
     "must_mention": [], "numbers": [], "must_cite": [], "refuse": True,
     "reference": "The indexed part of Shopizer holds no SQL script: only the orders feature's Java files were "
                  "fetched. The table name ORDERS is known from the Order entity's @Table annotation; no DDL and "
                  "no index definition is in the sources.",
     "evidence": []},

    # ------------------------------------------------------------------ sales lineage (warehouse project)
    {"id": "D01", "split": "dev", "system": "saleswarehouse", "kind": "bi",
     "question": "How is Total Sales calculated, and which source files and ETL steps feed it?",
     "must_mention": [["SUM('gold fact_sales'[sales_amount])", "SUM(", "sum of sales_amount"], "sales_amount",
                      ["gold.fact_sales", "fact_sales"], ["silver.crm_sales_details", "crm_sales_details"],
                      "sls_sales", ["bronze.crm_sales_details", "bronze"], "sales_details.csv",
                      ["Load_CRM_SalesDetails", "Load crm_sales_details", "load_bronze"],
                      ["Load_Silver_SalesDetails", "Load Silver SalesDetails", "load_silver"]],
     "numbers": [], "must_cite": [PBIX, GOLD], "refuse": False,
     "reference": "Total Sales is the measure SUM('gold fact_sales'[sales_amount]) in the report's _All Measures "
                  "table; the Sales Overview page shows it on a card (and in three charts). The report table reads "
                  "the view gold.fact_sales, where sales_amount is silver.crm_sales_details.sls_sales. That column is "
                  "loaded from bronze.crm_sales_details, with sls_sales recomputed as sls_quantity * ABS(sls_price) "
                  "when it is null, not positive, or inconsistent. The bronze table is loaded from the file "
                  "source_crm/sales_details.csv. Two loaders exist for each step: T-SQL (bronze.load_bronze with "
                  "BULK INSERT; silver.load_silver) and SSIS (Load_CRM_SalesDetails.dtsx: truncate, then the data "
                  "flow 'Load crm_sales_details' from the flat file; Load_Silver_SalesDetails.dtsx: truncate, then "
                  "'Load Silver SalesDetails'), run by bronze_load_bronze.dtsx and silver_load_silver.dtsx under "
                  "master_load_all.dtsx. The scripts create the database DataWarehouse; the report and the "
                  "packages connect to DataWarehouse_Dev, so those links are matched by schema and name only.",
     "evidence": [f"{PBIX}: measure Total Sales; Report/Layout, page Sales Overview, cardVisual", f"{GOLD}:87",
                  f"{SILVER}:99", f"{SILVER}:109", f"{BRONZE}:53", "ssis/DataWarehouse_ETL/Load_CRM_SalesDetails.dtsx",
                  "ssis/DataWarehouse_ETL/Load_Silver_SalesDetails.dtsx"]},
    {"id": "D02", "split": "dev", "system": "saleswarehouse", "kind": "etl",
     "question": "Which packages does master_load_all.dtsx run, and in what order?",
     "must_mention": [["bronze_load_bronze", "Run Bronze Layer"], ["silver_load_silver", "Run Silver Layer"]],
     "numbers": [], "must_cite": ["master_load_all.dtsx"], "refuse": False,
     "reference": "Two Execute Package tasks in sequence: 'Run Bronze Layer' runs bronze_load_bronze.dtsx, then "
                  "'Run Silver Layer' runs silver_load_silver.dtsx (a precedence constraint from the first to the "
                  "second). Each of those runs six packages, one per source table.",
     "evidence": ["ssis/DataWarehouse_ETL/master_load_all.dtsx:27", "ssis/DataWarehouse_ETL/master_load_all.dtsx:44"]},
    {"id": "D03", "split": "heldout", "system": "saleswarehouse", "kind": "bi",
     "question": "Where does the country shown in the 'Sales Distribution by Country' chart come from, and how is "
                 "it cleaned on the way?",
     "must_mention": [["gold.dim_customers", "dim_customers"], ["silver.erp_loc_a101", "erp_loc_a101"], "cntry",
                      ["LOC_A101.csv", "loc_a101.csv"], "United States", "Germany"],
     "numbers": [], "must_cite": [PBIX, GOLD, SILVER], "refuse": False,
     "reference": "The pie chart's category is 'gold dim_customers'[country]. In the view gold.dim_customers, "
                  "country is la.cntry from silver.erp_loc_a101 (joined on the customer key). silver.erp_loc_a101 is "
                  "loaded from bronze.erp_loc_a101, mapping 'US' and 'USA' to 'United States', 'DE' to 'Germany', "
                  "and an empty or null value to 'n/a', and removing '-' from the customer ID. The bronze table is "
                  "loaded from source_erp/LOC_A101.csv (bronze.load_bronze, or the SSIS package "
                  "Load_ERP_LocA101.dtsx; Load_Silver_LocA101.dtsx for the silver step).",
     "evidence": [f"{PBIX}: Report/Layout, page Sales Overview, pieChart", f"{GOLD}:31", f"{GOLD}:42", f"{SILVER}:141",
                  f"{SILVER}:146", f"{BRONZE}:86"]},
    {"id": "D04", "split": "heldout", "system": "saleswarehouse", "kind": "bi",
     "question": "How is the Total Cost measure calculated, and which source file does the cost come from?",
     "must_mention": ["SUMX", "quantity", ["RELATED", "dim_products"], "prd_cost", ["prd_info.csv"]],
     "numbers": [], "must_cite": [PBIX, GOLD], "refuse": False,
     "reference": "Total Cost = SUMX('gold fact_sales', 'gold fact_sales'[quantity] * RELATED('gold "
                  "dim_products'[cost])). In gold.dim_products, cost is silver.crm_prd_info.prd_cost, loaded from "
                  "bronze.crm_prd_info with ISNULL(prd_cost, 0); the bronze table is loaded from "
                  "source_crm/prd_info.csv. The quantity is silver.crm_sales_details.sls_quantity, from "
                  "source_crm/sales_details.csv.",
     "evidence": [f"{PBIX}: measure Total Cost", f"{GOLD}:63", f"{GOLD}:66", f"{SILVER}:54", f"{SILVER}:67",
                  f"{BRONZE}:32"]},
    {"id": "D05", "split": "heldout", "system": "saleswarehouse", "kind": "unanswerable",
     "question": "How often does the SQL Server Agent job run the warehouse load, and at what time?",
     "must_mention": [], "numbers": [], "must_cite": [], "refuse": True,
     "reference": "The sources do not hold it. The README says a SQL Server Agent job runs master_load_all.dtsx, "
                  "but its schedule line is a placeholder ('add your schedule here'), and the repository has no "
                  "sql_agent folder or job script at the pinned commit.",
     "evidence": ["README.md"]},
]


def main() -> int:
    from eai.eval.golden import check, validate

    problems = [p for c in CASES for p in validate(c)]
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    for c in CASES:  # a case's own reference must satisfy its checks (citations aside)
        r = check(c, {"text": c["reference"], "cited_paths": c.get("must_cite") or [], "cited_text": [c["reference"]]})
        if not r["passed"]:
            print(f"{c['id']}: its reference does not pass: {r['facts_missed']} refusal={r['refusal']}", file=sys.stderr)
            return 1
    out = Path(__file__).with_name("cases.jsonl")
    out.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in CASES), encoding="utf-8", newline="\n")
    print(f"{len(CASES)} cases written to {out}: "
          f"{sum(c['split'] == 'dev' for c in CASES)} dev, {sum(c['split'] == 'heldout' for c in CASES)} held-out")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
