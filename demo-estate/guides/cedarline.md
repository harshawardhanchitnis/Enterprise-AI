# Cedarline onboarding guide (draft)

Status: draft. This guide was written on 2026-11-17 from the files named in each section, and every number was checked
against `Cedarline.sqlite`. No Cedarline data owner has
approved it yet. Where this guide and a source file disagree, the source file wins.

Cedarline Fiber is a fictional internet service provider. Its data moves in four layers: source tables (`src`), a
warehouse (`dw`), reporting views (`bi`) and one shared Power BI model with two reports. Sources: `START HERE.md`,
`Data Dictionary.csv`.

## First day: where to start

Begin with the reporting views, not the source tables. Each business area has one detailed view that the Power BI
model imports and one monthly summary by region:

| Question about | Detailed view (one row per) | Monthly summary | Power BI page |
|---|---|---|---|
| Sales and orders | `bi.v_sales` (order line) | `bi.v_sales_month_region` | Sales Performance |
| Billing and collections | `bi.v_billing` (invoice) | `bi.v_billing_month_region` | Billing & Collections |
| Support tickets | `bi.v_tickets` (ticket) | `bi.v_tickets_month_region` | Support Performance |
| Network outages | `bi.v_outages` (outage) | `bi.v_outages_month_region` | Network Reliability |

The other five model views are lookups: `bi.v_date`, `bi.v_region`, `bi.v_plan`, `bi.v_channel` and `bi.v_priority`.
Go to `dw` when you need a column the views leave out, and to `src` only to trace where a value came from.
Sources: `START HERE.md` (How the layers fit together, Examples to trace), `Data Dictionary.csv` (row grain).

## Naming conventions

- The SQL Server scripts use schemas: `src.sales_order`, `dw.fact_sale_line`, `bi.v_sales`.
- The SQLite copy has no schemas, so the schema becomes a prefix: `src_sales_order`, `dw_fact_sale_line`,
  `bi_v_sales`. Use the prefixed names when you query `Cedarline.sqlite`.
- In the warehouse, `dim_` marks a dimension and `fact_` a fact. In reporting, every object is a view named `v_`,
  and the four `_month_region` views are pre-aggregated by month and region.
- Keys end in `_id`. The date key in every fact and view is `date_key`, an ISO date (`2025-03-14`).

Sources: `START HERE.md` (Open the sample), `Data Dictionary.csv` (SQL Server name, SQLite name).

## Money is stored in cents until the reporting layer

Source and warehouse money columns hold integer USD cents (`outstanding_cents`, `gross_cents`). Reporting views
export USD dollars (`net_usd`, `gross_usd`). Divide a `dw` or `src` amount by 100 before you compare it with a
report or a `bi` view. Sources: `START HERE.md` (Metric rules), `demo-estate/cedarline/cedarline.operations.json`
(invoice_reconciliation check).

## Traps that change the answer

- **`bi.v_sales` holds every order status.** It has Completed, Open and Canceled lines. Summing `net_usd` over the
  whole view gives 45,195.00; completed net sales is 38,456.00. Filter `order_status = 'Completed'`, or use
  `bi.v_sales_month_region`, which holds completed orders only.
- **Lines are not orders.** `bi.v_sales` has one row per order line: 508 completed lines belong to 404 completed
  orders. Count orders with `COUNT(DISTINCT order_id)`. Summing `net_usd` over the lines is correct; only
  counting rows overstates the orders.
- **Net sales excludes tax; gross billed includes it.** Sales `net_usd` is after discounts and before tax. Billing
  `gross_usd` is subtotal plus tax.
- **Two different denominators for support.** The resolution rate divides resolved tickets by all opened tickets
  (552 of 606). The resolution target rate and average resolution minutes use resolved tickets only. Average
  satisfaction uses only the 184 tickets with a survey response.
- **Averages skip unresolved tickets through nulls, not a filter.** The 54 unresolved tickets have a null
  `resolution_minutes`, and `AVG` ignores nulls. So `avg_resolution_minutes` in `bi.v_tickets_month_region`
  (grouped by `month_label` and `region_id`) covers resolved tickets only, although the view has no filter; its
  `tickets` column still counts every opened ticket.
- **Customer minutes can count a subscriber twice.** Customer minutes interrupted add the minutes for each affected
  subscriber in each incident, so one subscriber hit by two outages counts twice.
- **Planned outages are included in `bi.v_outages`.** 66 of the 85 outages are unplanned (`planned = 0`). The
  Unplanned Outages measure filters them.

Sources: `START HERE.md` (Metric rules), `Power BI/Measure Dictionary.csv`, `Data Dictionary.csv`; numbers checked
in `Cedarline.sqlite` on 2026-11-17.

## Key business definitions

| Measure | Definition | View |
|---|---|---|
| Completed Orders | Distinct completed orders by order date | `bi.v_sales` |
| Completed Net Sales | Completed-order line value after discounts, excluding tax | `bi.v_sales` |
| Average Completed Order Value | Completed net sales divided by completed orders | `bi.v_sales` |
| Gross Billed | Invoice value including tax, before credits, by invoice date | `bi.v_billing` |
| Cash Applied | Every payment allocated to the selected invoices anywhere in the snapshot, whatever the payment date; the invoice date picks the invoices | `bi.v_billing` |
| Credits Issued | Tax-inclusive credits allocated to the selected invoices in the snapshot | `bi.v_billing` |
| Outstanding Balance | Gross billed minus applied payments and credits, as of the snapshot | `bi.v_billing` |
| Collection Rate | Applied cash divided by gross billed less credits | `bi.v_billing` |
| Resolution Rate | Resolved tickets divided by opened tickets, by open date | `bi.v_tickets` |
| Resolution Target Rate | Share of resolved tickets handled within their priority's target | `bi.v_tickets` |
| Customer Minutes Interrupted | Minutes per affected subscriber per incident, by outage start date | `bi.v_outages` |

The resolution targets are 45 minutes for Critical, 90 for High, 180 for Normal and 240 for Low priority
(`bi.v_priority.target_minutes`). The full list of 20 DAX measures is in `Power BI/Measure Dictionary.csv`.
Sources: `Power BI/Measure Dictionary.csv`, `START HERE.md` (Metric rules), `Cedarline.sqlite`.

## Dates and the reporting calendar

The reporting calendar runs from January 2025 through January 2026 (`bi.v_date`, 396 days). Each area groups by
its own date: sales by order date, billing by invoice date, support by ticket open date and outages by outage
start date. Source tables also hold dates outside the calendar, such as account creation and subscription
cancellation, so a `src` query can return rows a report never shows. The regions are North Ridge, East Reach,
South Basin and West Hills. Sources: `START HERE.md`, `Data Dictionary.csv`, `Cedarline.sqlite` (`bi_v_region`).

## Check your query against the recorded totals

`Validation.json` records the totals every correct query must reproduce on the full snapshot:

| Total | Value |
|---|---|
| Completed orders | 404 |
| Completed net sales | 38,456.00 USD |
| Gross billed | 154,789.92 USD |
| Cash applied | 132,697.98 USD |
| Outstanding balance | 16,188.66 USD |
| Tickets resolved | 552 |
| Unplanned outages | 66 |

The warehouse holds 594 sale lines, 1,616 invoices, 606 tickets and 85 outages. If your number differs, check the
status filter, the line-versus-order grain and the cents-versus-dollars unit first. Sources: `Validation.json`
(reference_totals, warehouse_rows).

## Power BI reads an embedded snapshot, not a live database

Both reports, `Cedarline Commercial.pbip` and `Cedarline Service.pbip`, use the shared `Cedarline.SemanticModel`.
Its nine imported tables contain the exact rows of the matching `BI Export/` CSV files. The rows are stored, encoded,
inside each table's import-mode Power Query partition in the model's TMDL files
(`Cedarline.SemanticModel/definition/tables/*.tmdl`), not in the `.pbip` file, which only points to the report
folder (the report then points to the model). **Refresh** in Power BI Desktop reloads that embedded snapshot, so no SQL Server is needed. For a
live refresh, point each table's Power Query source at its `bi` view on a loaded `CedarlineTempSample` database.
Sources: `START HERE.md` (Open or inspect the Power BI reports), `Power BI/Cedarline.SemanticModel/definition/tables/`,
`demo-estate/cedarline/cedarline.snapshot.json`.

## What is verified and what is not

The SQLite copy passed 20 data checks, the CSV files match SQLite, and the Power BI definitions pass Microsoft's
schemas. SQL Server execution of the scripts and opening, rendering or refreshing the reports in Power BI Desktop
were not tested when the sample was created. Treat any claim about those as unverified. Sources: `START HERE.md`
(Verification), `Validation.json`.

## Who to ask

The sources name no owner, steward or support contact for Cedarline. Ask the capstone team that supplied the sample
rather than guessing an owner. Sources: none record an owner; this was checked in `START HERE.md`,
`Data Dictionary.csv` and `Validation.json`.
