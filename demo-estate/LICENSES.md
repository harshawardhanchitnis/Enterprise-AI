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

The WideWorldImporters `PostDeploymentScripts` folders (sample-data loaders) are fetched but not
indexed. Add each new source here, with its licence, before indexing it.
