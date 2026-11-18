# WideWorldImporters onboarding guide (draft)

Status: draft. This guide was written and checked on `2026-11-18`. Query totals were checked with read-only SELECTs in `data/sandbox/wideworldimporters.db`, and schema, load and report details against the files below. No data owner has approved this guide yet. Where this guide and a source file disagree, the source file wins.

## First day and where to start

For placed orders, start with `WideWorldImporters.Sales.Orders` and join `Sales.OrderLines` only when you need line details. For invoice-line revenue, open `WideWorldImportersDW.Fact.Sale`. Use `Dimension.City` for geography and `Dimension.Date` for the reporting calendar. Follow the two SQL Server projects and the SSIS project for object definitions. Read the local warehouse contract before using the sandbox.

Sources: `wwi-ssdt/wwi-ssdt/Sales/Tables/Orders.sql` and `OrderLines.sql`, `wwi-dw-ssdt/wwi-dw-ssdt/Fact/Tables/Sale.sql`, `demo-estate/wwi-operations/warehouse-contract.md`.

## Naming conventions and keys

The SQLite copy contains tables from the transactional database and selected tables from the separate warehouse database. Transactional `Sales.Orders` appears as `Orders`. Warehouse `Fact.Sale`, `Dimension.City` and `Dimension.Date` appear as `Fact_Sale`, `Dimension_City` and `Dimension_Date`. Quote spaced SQLite column names like `"City Key"`. Join the warehouse fact and city dimension on `"City Key"`. The transactional city uses `Cities.CityID` and has a different key.

Sources: `config/settings.yaml` (wideworldimporters sandbox), `demo-estate/wwi-operations/warehouse-contract.md`, `data/sandbox/wideworldimporters.db`.

## Money and units

Use `"Total Excluding Tax"` for before-tax sales, `"Tax Amount"` for tax and `"Total Including Tax"` for after-tax sales. Use the stored `Profit` to report profit. The values retain the database's monetary units. The warehouse totals are decimal amounts. There is no cents-to-dollars division. The OLTP `Sales.InvoiceLines.ExtendedPrice` includes tax.

Sources: `wwi-dw-ssdt/wwi-dw-ssdt/Fact/Tables/Sale.sql`, `wwi-ssdt/wwi-ssdt/Sales/Tables/InvoiceLines.sql`, `demo-estate/wwi-operations/warehouse-contract.md`.

## Traps that change the answer

- Each `Fact_Sale` row represents a sale line. For invoice counts from the fact, use `COUNT(DISTINCT "WWI Invoice ID")`. Placed order counts belong in `Orders`. The SQL Server fact declares a composite primary key on `Sale Key` and `Invoice Date Key`.
- A source city ID can have more than one warehouse version. Use the assigned `City Key` for a report join. When investigating the original lookup, the load picks the city version where the staged last-modified time is greater than `Valid From` and less than or equal to `Valid To`. An unresolved lookup uses key `0`.
- Filter a sales period on `Invoice Date Key` when the question asks about invoices. `Delivery Date Key` is a separate role and can be NULL. For a named month in natural-language SQL, a start date inclusive and next-month start exclusive preserves the full month.

Sources: `wwi-dw-ssdt/wwi-dw-ssdt/Fact/Tables/Sale.sql`, `Dimension/Tables/City.sql`, `Integration/Stored Procedures/MigrateStagedSaleData.sql`, `demo-estate/wwi-operations/warehouse-contract.md`, `data/sandbox/wideworldimporters.db`.

## Dates and definitions

`Dimension_Date` supplies calendar and fiscal labels. Join its `Date` column to the fact's invoice date for invoice-period reporting. The registered dated metrics take inclusive start and end dates. Confirm the period and date role before comparing a query to a chart. The sandbox is a historical snapshot.

Sources: `wwi-dw-ssdt/wwi-dw-ssdt/Dimension/Tables/Date.sql`, `demo-estate/wwi-operations/warehouse-contract.md`, `demo-estate/wwi-operations/warehouse.operations.json`, `data/sandbox/wideworldimporters.db`.

## Check your query against the sample

| Read-only SELECT result | Expected |
|---|---:|
| `COUNT(*)` from `Orders` | `73,595` |
| `COUNT(*)` from `Fact_Sale` | `228,265` sale lines |
| `COUNT(DISTINCT "WWI Invoice ID")` from `Fact_Sale` | `70,510` |
| First and last `Invoice Date Key` | `2013-01-01` and `2016-05-31` |
| Sale lines with missing `Delivery Date Key` | `284` |
| `ROUND(SUM("Total Excluding Tax"), 2)` | `172,261,341.20` |
| `ROUND(SUM("Tax Amount"), 2)` | `25,782,098.25` |
| `ROUND(SUM("Total Including Tax"), 2)` | `198,043,439.45` |

Sources: `data/sandbox/wideworldimporters.db` (read-only SELECTs over `Orders` and `Fact_Sale`).

## How the reports get their data

`DailyETLMain.dtsx` coordinates the load from the transactional database into the warehouse. Dimensions load before facts. For sales, the staged rows are assigned warehouse dimension keys during `Integration.MigrateStagedSaleData`, then written to `Fact.Sale`. `WWIDW-Sales.pbix` uses warehouse data for historical sales. Its `Query1` table reads `Fact.Sale` and warehouse dimensions. The layout shows before-tax sales and profit. The operational `WWI-SalesOrders.pbix` uses `Website.SalesOrders` and `Website.SalesOrderLines` and shows order-price aggregations. Follow the dashboard README to configure the SQL Server connection in Desktop.

Sources: `wwi-ssis/wwi-ssis/DailyETLMain.dtsx`, `wwi-dw-ssdt/wwi-dw-ssdt/Integration/Stored Procedures/MigrateStagedSaleData.sql`, `power-bi-dashboards/README.md`, `WWIDW-Sales.pbix` and `WWI-SalesOrders.pbix` (model sources and report layouts).

## Verification and who to ask

The warehouse DDL and lineage cover more than the local rows. Only `Fact.Sale`, `Dimension.City` and `Dimension.Date` are present from the DW backup in this sandbox. The sample files give no live job schedule, refresh timestamp or named data owner for this checkout. The queries above check the SQLite copy. SSIS execution and Desktop refresh were outside this guide's checks.

Sources: `config/settings.yaml`, `demo-estate/wwi-operations/warehouse-contract.md`, `power-bi-dashboards/README.md`.
