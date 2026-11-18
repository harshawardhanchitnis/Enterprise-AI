# CommerceOps onboarding guide (draft)

Status: draft. This guide was written and checked on `2026-11-18`. Query totals were checked with read-only SELECTs in `data/sandbox/commerceops.db`, and job and report details against the files below. No data owner has approved this guide yet. Where this guide and a source file disagree, the source file wins.

## First day and where to start

Start with `v_daily_sales` for a daily or segment total. For an individual order, open `fact_sales`. To see why an order is missing, compare `landing_orders` and `staging_orders` with the fact. For a stale report, read the freshness runbook and compare the latest job attempt with its latest successful completion.

Sources: `demo-estate/commerce/warehouse/00_schema.sql`, `02_load.sql`, `03_reporting_view.sql`, `demo-estate/commerce/runbooks/sales-freshness.md`.

## Naming conventions and row grain

The SQL Server model reads `CommerceOps.dbo.v_daily_sales`. In SQLite, use the unqualified name `v_daily_sales`. `landing_orders` and `staging_orders` hold versions of orders. `fact_sales` holds one retained order per `order_id`. `v_daily_sales` groups those facts by `order_day` and customer `segment`. Use `SUM(order_count)` on the view to count orders. `COUNT(*)` on the view counts day and segment groups.

Sources: `demo-estate/commerce/warehouse/00_schema.sql`, `02_load.sql`, `03_reporting_view.sql`, `demo-estate/commerce/runbooks/sales-glossary.md`.

## Money and units

Amounts are integer USD cents. `gross_cents` includes tax. Net revenue subtracts `tax_cents` and `refund_cents` once from `gross_cents`. The view exposes `net_revenue_cents`, and the Power BI model carries those same cents as `amount_cents`. Divide by `100` to display dollars.

Sources: `demo-estate/commerce/warehouse/03_reporting_view.sql`, `demo-estate/commerce/runbooks/sales-glossary.md`, `demo-estate/commerce/powerbi/CommerceSales.SemanticModel/definition/tables/Daily Sales.tmdl`.

## Traps that change the answer

- Pick the highest `ingest_seq` per `order_id` before checking the order. If that version is invalid, exclude the order. In the sample, order `1002` keeps the replay with a recorded refund of `3,000` cents.
- Join to `dim_customer` by `customer_id`. An unknown customer or a NULL refund drops the chosen order. A refund of zero is valid. The load also rejects negative tax or refunds and gross amounts below the sum of tax and refunds.
- A landed replay can inflate a row count. For file arrival, compare distinct order IDs with `arrival_manifest`. For revenue, use the retained facts or the approved view.
- Measure freshness from the last successful completion. A later failure still matters for investigation. A failed input check flags a possible report issue. The warehouse may already have excluded the invalid rows.

Sources: `demo-estate/commerce/warehouse/01_seed.sql`, `02_load.sql`, `demo-estate/commerce/retail.operations.json`, `demo-estate/commerce/runbooks/sales-glossary.md`, `data/sandbox/commerceops.db`.

## Definitions and operating dates

`Net Revenue Cents` measures the net revenue from retained orders for the selected days and segments. The sales date is `order_day`. The scripted `Commerce warehouse load` has a daily `02:30` start and calls `CommerceDaily.dtsx` before running `dbo.VerifySales`. The runbook targets a successful completion within `24` hours. The operations catalogue supplies synthetic job history. It evaluates that history at its recorded snapshot time.

Sources: `demo-estate/commerce/powerbi/CommerceSales.SemanticModel/definition/tables/Daily Sales.tmdl`, `demo-estate/commerce/sqlagent/Jobs/CommerceNightly.sql`, `demo-estate/commerce/retail.operations.json`, `demo-estate/commerce/runbooks/sales-freshness.md`.

## Check your query against the sample

| Read-only SELECT result | Expected |
|---|---:|
| `COUNT(*)` and `COUNT(DISTINCT order_id)` from `landing_orders` | `6` rows, `5` orders |
| `COUNT(*)` from `fact_sales` | `3` orders |
| `SUM(gross_cents)`, `SUM(tax_cents)`, `SUM(refund_cents)` from `fact_sales` | `42,000`, `7,000`, `3,000` cents |
| `SUM(net_revenue_cents)` from `v_daily_sales` | `32,000` cents |
| `SUM(net_revenue_cents)` from `v_daily_sales` for `2026-11-12` | `27,000` cents |
| Manifest and arrived distinct orders on `2026-11-13` | `4` expected, `3` arrived |

Sources: `data/sandbox/commerceops.db`, `demo-estate/commerce/warehouse/01_seed.sql`, `02_load.sql`, `03_reporting_view.sql`.

## How reports get their data

Follow the warehouse from `landing_orders` through `staging_orders` and `fact_sales` to `v_daily_sales`. The local replay uses SQL. The SSIS file describes the staging and fact-load steps. `CommerceSales.pbip` and `CommerceRevenueReview.pbip` use `CommerceSales.SemanticModel`. Its Power Query partition imports `dbo.v_daily_sales` from SQL Server and renames `net_revenue_cents` to `amount_cents`. The operations and finance workspace bindings are synthetic.

Sources: `demo-estate/commerce/warehouse/02_load.sql`, `03_reporting_view.sql`, `demo-estate/commerce/ssis/CommerceDaily.dtsx`, `demo-estate/commerce/warehouse.powerbi.json`, `demo-estate/commerce/powerbi/CommerceSales.Report/definition.pbir`, `CommerceRevenueReview.Report/definition.pbir`, `CommerceSales.SemanticModel/definition/tables/Daily Sales.tmdl`.

## Verification and limits

The query totals above come from SQLite. The earlier project integration check exercised the warehouse SQL and a sample Agent job on local SQL Server. SSIS runtime execution, Power BI Desktop refresh and live workspace deployment remain unverified.

Sources: `data/sandbox/commerceops.db`, `docs/estate-operations.md`.

## Who to ask

Start with the freshness runbook and show the capstone team the failed check, the affected order IDs, and the last success recorded in the operations catalogue. The sample files give no named data owner or notification contact.

Sources: `demo-estate/commerce/runbooks/sales-freshness.md`, `demo-estate/commerce/retail.operations.json`.
