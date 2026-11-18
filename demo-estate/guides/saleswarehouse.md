# Sales warehouse onboarding guide (draft)

Status: draft. This guide was written and checked on `2026-11-18` from the pinned SQL, SSIS, CSV and report files. Its file counts and model details come from those artifacts. No data owner has approved this guide yet. Where this guide and a source file disagree, the source file wins.

## First day and where to start

Start in Gold with `gold.fact_sales`, `gold.dim_customers` and `gold.dim_products`. Read the data catalog for column names and the Gold SQL for the actual joins and filters. Follow a questionable sale to `silver.crm_sales_details`, then `bronze.crm_sales_details` and `datasets/source_crm/sales_details.csv`. Gold is the reporting layer.

Sources: `data/repos/sql_data_warehouse_project/docs/data.catalog.md`, `scripts/gold/ddl.gold.sql`, `scripts/silver/proc_load_silver.sql`, `scripts/bronze/create_tables.sql`.

## Naming and database conventions

Bronze holds raw CRM and ERP inputs. Silver cleans and standardizes those rows. Gold exposes `3` SQL views with star-schema names. The SQL initialization script uses `DataWarehouse`. The checked-in SSIS connections and Power BI model refer to `DataWarehouse_Dev`. Verify the server, database and schema for your chosen route before comparing results.

Sources: `data/repos/sql_data_warehouse_project/scripts/init_databse.sql`, `scripts/gold/ddl.gold.sql`, `ssis/DataWarehouse_ETL/Load_CRM_SalesDetails.dtsx`, `power bi/Power Bi dashboard datawarehouse.pbix`, `docs/new-sources.md` (Power BI trace).

## Money and units

`sales_amount` is the line value and `price` is the unit price. Both are integer amounts in the source's monetary units. The catalog does not name a currency. `quantity` counts units. The Silver SQL can recalculate invalid or inconsistent sales as quantity times absolute input price. It uses `NULLIF(sls_quantity, 0)` when inferring a unit price from a sale.

Sources: `data/repos/sql_data_warehouse_project/docs/data.catalog.md`, `scripts/silver/ddl.silver.sql`, `scripts/silver/proc_load_silver.sql`, `scripts/gold/ddl.gold.sql`.

## Traps that change the answer

- A Gold sale row comes from a source sales line. Use `COUNT(DISTINCT order_number)` to count orders. Sum `sales_amount` for a line-based sales total.
- `gold.dim_products` filters to rows whose `prd_end_dt` is NULL. It exposes the current product rows. The fact left joins both dimensions, so an unmatched dimension key can remain NULL.
- The Gold keys use `ROW_NUMBER()` in views. Use the keys supplied by the same set of Gold views. Changes to the source rows or their ordering can change these generated keys.
- `order_date`, `shipping_date` and `due_date` are separate. Silver maps a zero or a value with a length other than `8` to NULL for the date columns before casting the remaining values. Use `order_date` for the report's sales trend.
- The catalog calls the product field `maintenance_required`. The Gold view emits `maintenance`. Read the SQL when writing a query.

Sources: `data/repos/sql_data_warehouse_project/scripts/gold/ddl.gold.sql`, `scripts/silver/proc_load_silver.sql`, `tests/quality_checks.gold.sql`, `docs/data.catalog.md`, `power bi/Power Bi dashboard datawarehouse.pbix` (Sales Overview layout).

## How the load and reports get their data

The `6` CRM and ERP CSV inputs feed Bronze. `master_load_all.dtsx` invokes `bronze_load_bronze.dtsx` and then `silver_load_silver.dtsx`. The T-SQL path has its own load scripts, and `ddl.gold.sql` defines the reporting views. In the PBIX layout, `Sales Overview` uses Gold sales for trends by order date and joins the business context of customer country and product category. In the model, `Total Sales` sums `sales_amount` and `Total Orders` counts distinct `order_number`. The report layout has `4` pages.

Sources: `data/repos/sql_data_warehouse_project/datasets/` (CRM and ERP CSV files), `scripts/gold/ddl.gold.sql`, `ssis/DataWarehouse_ETL/master_load_all.dtsx`, `power bi/Power Bi dashboard datawarehouse.pbix` (DAX and report layout), `docs/new-sources.md` (Power BI trace).

## Verification and who to ask

The capstone indexes the definitions. There is no configured `saleswarehouse` SQL sandbox. The Gold quality SQL checks duplicate dimension keys and missing dimension matches. This guide did not execute the load, refresh the PBIX or certify query totals. The README gives a placeholder job schedule. The pinned tree contains the SSIS master but does not supply the job script mentioned in the README. No data owner or deployed refresh time is recorded. Use the upstream issue channel for source questions.

Sources: `config/settings.yaml` (sandboxes), `data/repos/sql_data_warehouse_project/README.md`, `tests/quality_checks.gold.sql`, `ssis/DataWarehouse_ETL/master_load_all.dtsx` and the pinned Git tree.
