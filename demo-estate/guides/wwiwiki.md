# WideWorldImporters documentation wiki onboarding guide (draft)

Status: draft. This guide was written and checked on `2026-11-18` against the pinned Microsoft Markdown pages and the corresponding SQL Server project files. No data owner has approved this guide yet. Where this guide and a source file disagree, the source file wins.

## First day and where to start

Read `wide-world-importers-what-is.md` for the fictional wholesale business. Use the OLTP catalog for operational schemas and the DW catalog for the dimensional model. Read `wide-world-importers-perform-etl.md` for the load sequence and the separate install pages for prerequisites. Ask under `wideworldimporters` when you need actual DDL, a report definition, or a calculation from the capstone sandbox.

Sources: `data/repos/wwi-docs/docs/samples/wide-world-importers-what-is.md`, `wide-world-importers-oltp-database-catalog.md`, `wide-world-importers-dw-database-catalog.md`, `wide-world-importers-perform-etl.md`, `config/settings.yaml`.

## Naming conventions and links to SQL

The wiki uses SQL Server names. `Sales.Invoices` and `Sales.InvoiceLines` are OLTP objects. `Fact.Sale` and `Dimension.City` are DW objects. The pinned docs and the SQL Server projects are separate sources. The wiki's fully qualified mentions can link to graph objects in `wideworldimporters` when they resolve uniquely. A bare name such as `Sale` may have a possible link. Use the SQL definition to confirm the object and its grain.

Sources: `data/repos/wwi-docs/docs/samples/wide-world-importers-dw-database-catalog.md`, `docs/new-sources.md` (wiki mention links), `config/settings.yaml`.

## Traps that change the answer

- The DW catalog names `Warehouse.PackageType` in its StockItem source list. The checked-in OLTP DDL defines `Warehouse.PackageTypes`. Use the plural table name for SQL and lineage.
- The wiki describes the full DW. The SQL project defines `Fact.Order` and `Fact.Purchase`. This capstone's SQLite copy omits both tables. The configured warehouse extract is limited to `Fact.Sale`, `Dimension.City` and `Dimension.Date`.
- The ETL page explains the daily-load design and how to create and schedule a job. It gives no observed run history, deployed schedule or refresh time for the capstone.
- Sample generation can change the date range and row counts. The warehouse enlargement procedure targets `2012` as optional history. Check the sandbox itself before claiming the presence of any generated dates.

Sources: `data/repos/wwi-docs/docs/samples/wide-world-importers-dw-database-catalog.md`, `wide-world-importers-perform-etl.md`, `wide-world-importers-generate-data.md`, `wwi-ssdt/wwi-ssdt/Warehouse/Tables/PackageTypes.sql`, `wwi-dw-ssdt/wwi-dw-ssdt/Application/Stored Procedures/Configuration_PopulateLargeSaleTable.sql`, `config/settings.yaml`.

## Definitions and ETL workflow

The OLTP project records transactions. The DW catalog describes a star schema with staging under `Integration`. The ETL page and `DailyETLMain.dtsx` show a date-dimension step and dimension loads before fact loads. Read the matching extraction and migration procedures to see a column's exact expression or a cutoff predicate.

Sources: `data/repos/wwi-docs/docs/samples/wide-world-importers-oltp-database-catalog.md`, `wide-world-importers-dw-database-catalog.md`, `wide-world-importers-perform-etl.md`, `wwi-ssis/wwi-ssis/DailyETLMain.dtsx`, `wwi-dw-ssdt/wwi-dw-ssdt/Integration/Stored Procedures/MigrateStagedSaleData.sql`.

## Verification and who to ask

Use the wiki for documented intent and deployment instructions. Use the SQL project for exact identifiers and executable definitions, and the `wideworldimporters` sandbox for row checks. No sandbox is attached to `wwiwiki`. This guide checked the cited names and sample coverage against the checkout. The wiki gives no capstone data owner. Ask the capstone team about its extract and the upstream docs project about documentation issues.

Sources: `config/settings.yaml`, `docs/new-sources.md` (wiki source), `data/repos/wwi-docs/docs/samples/wide-world-importers-perform-etl.md`.
