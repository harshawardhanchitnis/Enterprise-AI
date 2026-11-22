# Demo estate licences

The capstone allows only material we can redistribute. Every source in `config/settings.yaml`
is listed here with its licence before it is indexed.

| Source | What it is | Licence | How we get it |
|---|---|---|---|
| petclinic | [Spring PetClinic](https://github.com/spring-projects/spring-petclinic), Java Spring Boot sample application | Apache License 2.0 (`LICENSE.txt` in the repository) | Cloned by `scripts/fetch_demo_estate.py`; not committed to this repository |
| analytics | SQL views over the PetClinic schema | Written by the team for this project | In this repository |
| context | Glossary and project notes | Written by the team for this project | In this repository |
| petclinic-api | OpenAPI specification (`src/main/resources/openapi.yml`) of [Spring PetClinic REST](https://github.com/spring-petclinic/spring-petclinic-rest) | Apache License 2.0 (`LICENSE.txt` in the repository) | Sparse-cloned (that file and the licence only) by `scripts/fetch_demo_estate.py`; not committed |
| bi | `ClinicOperations` Power BI project (TMDL semantic model, PBIR report) over the analytics views | Written by the team for this project | In this repository |
| wwi-oltp | [WideWorldImporters](https://github.com/microsoft/sql-server-samples/tree/master/samples/databases/wide-world-importers) OLTP database project (`wwi-ssdt`): tables, views, stored procedures, functions | MIT License (`license.txt` at the root of microsoft/sql-server-samples) | Sparse-cloned by `scripts/fetch_demo_estate.py`; not committed to this repository |
| wwi-dw | WideWorldImportersDW data warehouse project (`wwi-dw-ssdt`): dimensions, facts, staging tables, load procedures | MIT License (same repository) | Same sparse clone |
| wwi-etl | `DailyETLMain.dtsx`, the SSIS package that loads the warehouse from the OLTP database (`wwi-ssis`) | MIT License (same repository) | Same sparse clone |
| wwi-bi | `WWI-SalesOrders.pbix` and `WWIDW-Sales.pbix` (`power-bi-dashboards`) | MIT License (same repository) | Same sparse clone |
| shopizer | [Shopizer](https://github.com/shopizer-ecommerce/shopizer), a Java e-commerce application: the orders feature only (50 Java files: `OrderApi` and the other order endpoints, the order facades, services, repositories and entity classes) | Apache License 2.0 (`LICENSE.md` in the repository) | Sparse fetch by `scripts/fetch_demo_estate.py`, pinned to commit `6a4a0a65a3408ee8f62597b51d1b3aac24b77dee`; not committed |
| dwh-sql, dwh-etl, dwh-bi, dwh-docs | [Data Warehouse and Analytics Project](https://github.com/Anikalfa/sql_data_warehouse_project): T-SQL scripts for a bronze/silver/gold warehouse, 15 SSIS packages, one Power BI report, its README and data catalog | MIT License (`LICENSE`, © 2026 Md. Anik Chowdhury) | Fetched by `scripts/fetch_demo_estate.py`, pinned to commit `24772712c7200498601fdde77ddef15b4506cd1d`, without the SSIS build copies (`obj/`, `bin/`); not committed |

**Shopizer's pin.** Upstream has no tag named `3.2.7`: `3.2.7` is a branch. The pin is the commit that branch
pointed to on 15 November 2026, and the fetch script fails if the checkout resolves to anything else.

**The warehouse project's CSV files are fetched but not indexed.** The six files under `datasets/`
(`source_crm`, `source_erp`) are byte-identical (same Git blob hashes) to the files under `01_datasets/` of
[DataWithBaraa/sql-data-warehouse-project](https://github.com/DataWithBaraa/sql-data-warehouse-project)
(MIT, © 2024 Baraa Khatib Salkini; commit `aabd4928`, checked on 15 November 2026). The pinned repository
does not credit that project. Where the tutorial's data itself came from is not stated there and was not
established. **Before a submission includes these files or their rows,** credit the DataWithBaraa project
and its MIT licence, and confirm the origin of the data. The graph names the files (which loader reads
which file) and never holds their content.

**WideWorldImporters backups.** `WideWorldImporters-Full.bak` and `WideWorldImportersDW-Full.bak` come from
Microsoft's release [wide-world-importers-v1.0](https://github.com/microsoft/sql-server-samples/releases/tag/wide-world-importers-v1.0)
(MIT, same repository), downloaded and hash-checked by `python scripts/fetch_demo_estate.py --backups`.
They are restored once in a throwaway SQL Server 2022 Developer container to build the read-only sandbox;
neither the backups nor the sandbox are committed.

The WideWorldImporters `PostDeploymentScripts` folders (sample-data loaders) are fetched but not
indexed. Add each new source here, with its licence, before indexing it.

The `commerceops` estate in `demo-estate/commerce/` is team-authored. All order records and job
history are synthetic. The two Power BI workspaces and the fulfilment URL are fixtures.

**dbt codegen integration project.** dbt Labs' [dbt-codegen integration project](https://github.com/dbt-labs/dbt-codegen/tree/ec19358e76edf09db8ab1a11d69fa3140c6c08d4/integration_tests)
is pinned to `ec19358e76edf09db8ab1a11d69fa3140c6c08d4` under
[Apache 2.0](https://github.com/dbt-labs/dbt-codegen/blob/ec19358e76edf09db8ab1a11d69fa3140c6c08d4/LICENSE).
The fetch includes the project file, models, tests, and three seed CSVs. The index uses the seed headers.

**Dagster assets + dbt + Python example.** The Dagster project's [assets_dbt_python example](https://github.com/dagster-io/dagster/tree/939bd1ea940e326044090aa4f25b79962c9c3fd4/examples/assets_dbt_python)
is pinned to `939bd1ea940e326044090aa4f25b79962c9c3fd4` under
[Apache 2.0](https://github.com/dagster-io/dagster/blob/939bd1ea940e326044090aa4f25b79962c9c3fd4/LICENSE).
The fetch includes the example's Python assets, its dbt project and README, and the repository licence; the lock file is left out.

**WideWorldImporters documentation.** Microsoft and contributors' [SQL documentation](https://github.com/MicrosoftDocs/sql-docs/tree/b2c0f105ac46c2886471d04548b55bdc2d7409e4/docs/samples)
is pinned to `b2c0f105ac46c2886471d04548b55bdc2d7409e4` under
[CC BY 4.0](https://github.com/MicrosoftDocs/sql-docs/blob/b2c0f105ac46c2886471d04548b55bdc2d7409e4/LICENSE).
The nine `wide-world-importers*.md` pages are split into indexed excerpts and linked to sample assets.
Passages identify the original file, line range, and revision. Both checkouts live in ignored `data/repos/`.

The contracts, metric definitions, quality rules and notes in `demo-estate/wwi-operations/` are
team-authored. Their queries run against the existing Microsoft sample; they add no third-party rows
and do not create a live refresh or job-history claim.


**Cedarline Fiber.** The `Sample Data/` package was generated for the IIT Bombay capstone. It
contains synthetic source and reporting CSVs, a SQLite database, SQL Server scripts, dictionaries,
validation checksums and two editable Power BI reports sharing a model. The team-authored mappings
and metric checks are in `demo-estate/cedarline/`. No separate public licence is specified for these
team materials. Confirm redistribution terms with the project team before reusing them outside the
capstone. See [the sample guide](../Sample%20Data/START%20HERE.md) for the package inventory.
