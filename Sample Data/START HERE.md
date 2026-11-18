# Cedarline Fiber sample data

Cedarline Fiber is a fictional internet service provider. This temporary dataset was generated for the IIT Bombay capstone. Account, employee, network, billing and operating records are synthetic. The reporting calendar runs from January 2025 through January 2026. Source records include supporting dates outside that calendar, such as account creation and subscription cancellation.

## Open the sample

| What you want to do | Open |
|---|---|
| Query the populated database now | `Cedarline.sqlite` in a SQLite client. Object names use prefixes such as `src_sales_order`, `dw_fact_sale_line`, and `bi_v_sales`. |
| Read the rows without a database | `Source CSV/` for all 100 source tables and `BI Export/` for all 13 reporting views. Files are UTF-8 and empty cells represent nulls. |
| Recreate the database in SQL Server | Run the scripts in `SQL Server/` in number order using the instructions below. |
| Open the sales and finance report | `Power BI/Cedarline Commercial.pbip` has Sales Performance and Billing & Collections pages. |
| Open the service report | `Power BI/Cedarline Service.pbip` has Support Performance and Network Reliability pages. |
| Look up objects and calculations | `Data Dictionary.csv` lists grains, fields and foreign keys. `Power BI/Measure Dictionary.csv` lists the DAX formulas and associated views. |
| Check the results | `Validation.json` records observed rows, reconciled totals, and verification coverage. `SHA256SUMS.txt` lists the package file hashes. |

## How the layers fit together

| Layer | What is included |
|---|---|
| Source `src` | 100 populated tables and 49,796 rows. Ten areas cover organization, customer and consent records, plans, sales, installation, billing, support, network, inventory, and marketing. |
| Warehouse `dw` | Six dimensions for date, region, customer, plan, sales channel, and support priority. Four populated facts cover sales lines, invoices, tickets, and outages. |
| Reporting `bi` | Nine detailed SQL views feed the shared Power BI model. Four additional views summarize sales, billing, support, and outages by month and region. |
| Power BI | Two editable PBIP reports and one shared TMDL semantic model. The model includes nine imported tables, 12 relationships, and 20 DAX measures. The reports contain four pages and 20 visuals. |

### Examples to trace

| Source records | Warehouse | SQL reporting view | Power BI measure and page |
|---|---|---|---|
| `src.sales_order`, `src.sales_order_line`, `src.order_status`, `src.order_discount` | `dw.fact_sale_line` | `bi.v_sales` | Completed Net Sales on Sales Performance |
| `src.invoice`, `src.invoice_line`, `src.payment_allocation`, `src.credit_memo` | `dw.fact_invoice` | `bi.v_billing` | Outstanding Balance on Billing & Collections |
| `src.support_ticket`, `src.ticket_priority`, `src.ticket_status`, `src.satisfaction_response` | `dw.fact_ticket`, `dw.dim_priority` | `bi.v_tickets`, `bi.v_priority` | Resolution Target Rate on Support Performance |
| `src.service_outage`, `src.outage_impact`, `src.network_node`, `src.site`, `src.market` | `dw.fact_outage` | `bi.v_outages`, `bi.v_region` | Customer Minutes Interrupted on Network Reliability |

## Recreate the sample in SQL Server

Use an SQL Server instance where you can create a demo database. The scripts are a one-time load into an empty `CedarlineTempSample` database.

1. Run `00 Create Database.sql` in SSMS. If the named demo database already exists, confirm it is empty before loading.
2. Select `CedarlineTempSample` in the connection database selector. Run `01 Create Source Tables.sql` and `02 Load Source Data.sql`.
3. Run `03 Build Warehouse.sql`. It builds and populates the dimensions and loads each fact at its documented grain.
4. Run `04 Create Reporting Views.sql` and `05 Query And Verify.sql`. Compare the totals to `Validation.json`.

For a quick check against the included SQLite edition, run this query. It returns 404 orders and 38,456.00 in completed net sales.

```sql
SELECT SUM(completed_orders) AS completed_orders,
       ROUND(SUM(net_usd), 2) AS completed_net_sales_usd
FROM bi_v_sales_month_region;
```

## Open or inspect the Power BI reports

Keep the entire `Power BI` directory together. Open either `.pbip` in a Power BI Desktop version that supports PBIP/PBIR, then use **Home → Refresh** to load the embedded sample snapshot. Each imported table contains the exact bytes of its matching `BI Export/` CSV. The snapshot uses the shown SQL reporting views as its source of record and needs no server path or account to read the embedded rows. Both report definitions point to `Cedarline.SemanticModel` by a relative path. [Microsoft Power BI Project guidance](https://learn.microsoft.com/en-us/power-bi/developer/projects/projects-overview)

The editable report definitions are in each `.Report/definition/` folder. The shared model includes relationships, DAX measures and Power Query partitions in its `.SemanticModel/definition/` folder. If you load the SQL Server copy and want a live database refresh, change the Power Query source for each table to its named `bi` view on the demo database. The current definitions read the embedded snapshot. [Microsoft report folder guidance](https://learn.microsoft.com/en-us/power-bi/developer/projects/projects-report)

## Metric rules

- Source and warehouse money is stored in integer USD cents. Reporting views export USD dollars.
- Sales counts distinct completed orders at order date. Net sales deducts discounts and excludes tax. An order can have several lines.
- Billing groups by invoice date. Gross billed includes tax. Applied payments and credits cover all events allocated to each selected invoice in the snapshot. Outstanding balance equals gross billed minus applied payments and credits.
- Support groups by ticket open date. The resolution rate uses all opened tickets as its denominator. Average elapsed resolution time and the target rate use resolved tickets. Satisfaction uses the subset with a survey response.
- Network groups by outage start date. Customer minutes add the minutes per affected subscriber and incident. The same subscriber can be counted in several incidents.

## Verification

The SQLite copy passed 20 data checks, including integrity, foreign keys, fact grains, and source-to-report totals. All source and reporting CSV files matched SQLite. The 35 Power BI JSON definitions passed Microsoft’s published schemas. Microsoft’s model library loaded the TMDL definitions, all 12 relationship keys matched, and the nine embedded snapshots matched the exported views byte for byte. Expected totals from the embedded rows matched the SQL results.

Microsoft ScriptDom parsed the six SQL Server scripts. SQL Server execution and Power BI Desktop opening, rendering, and refresh were unavailable in the creation environment and remain unverified.
