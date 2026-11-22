# Datasets

The assistant is indexed on eight systems. This page says what each dataset is, how big it is, where it comes
from, its licence, and how to get it on a new machine. After cloning:

```bash
python scripts/fetch_demo_estate.py    # the public source projects, at pinned commits, into data/repos
python scripts/install_datasets.py     # the sample databases below, into data/sandbox (checksums verified)
eai ingest                             # build the index
```

## In this repository

| Dataset | Where | Size | What it holds | Licence |
|---|---|---:|---|---|
| Cedarline Fiber | `Sample Data/` | 7 MB | A synthetic fiber ISP: 100 source tables (49,796 rows), a warehouse (6 dimensions, 4 facts), 13 reporting views, two Power BI reports with a shared TMDL model (20 DAX measures), a data dictionary, CSV exports and `Validation.json`. `Cedarline.sqlite` holds 110 tables and 13 views (53,531 rows). | Generated for the IIT Bombay capstone; all people and contacts are synthetic (`@example.invalid`) |
| PetClinic sample database | `datasets/sandbox/petclinic.db` | 40 KB | Spring PetClinic's sample rows (10 owners, 13 pets, 6 vets, 4 visits) and the team's analytics views | Apache 2.0 (Spring PetClinic) |
| CommerceOps sample database | `datasets/sandbox/commerceops.db` | 28 KB | The team-written retail operations estate: landed orders, replays, a manifest, facts and the daily sales view | Written by the team |
| WideWorldImporters sample database | `datasets/sandbox/wideworldimporters.db.zip` | 67 MB zipped, 293 MB unzipped | Microsoft's WideWorldImporters OLTP tables plus `Fact_Sale`, `Dimension_City` and `Dimension_Date` from the warehouse: 34 tables, 1,403,473 rows, 2013 to 2016. Password hashes and photos were blanked when it was built (`wideworldimporters.json` lists them). | MIT (microsoft/sql-server-samples) |
| Onboarding guides | `demo-estate/guides/` | small | One draft guide per system: conventions, traps, definitions, totals to check | Written for this project |
| Team-written estate files | `demo-estate/` | small | CommerceOps, the PetClinic analytics views and Power BI project, WWI operations contracts, Cedarline bindings | Written by the team; see `demo-estate/LICENSES.md` |

`datasets/SHA256SUMS.txt` lists the checksum of every packed file and of the unzipped WideWorldImporters database.
Git stores both folders byte for byte (`.gitattributes`), so the Cedarline package's own `SHA256SUMS.txt` keeps
matching too.

## Fetched by `scripts/fetch_demo_estate.py`

These are other people's public projects. They are fetched at pinned commits, with their licences, rather than
copied into this repository. `data/repos/fetched.json` records what was fetched.

| Dataset | Size | What it holds | Licence |
|---|---:|---|---|
| Spring PetClinic and the PetClinic REST OpenAPI spec | 2.6 MB | Java Spring Boot application code and the REST API definition | Apache 2.0 |
| WideWorldImporters projects (`sql-server-samples`) | 17 MB | OLTP and warehouse SSDT projects, the SSIS ETL package, two `.pbix` reports | MIT |
| Shopizer | 0.8 MB | The orders feature of a Java e-commerce platform (50 files) | Apache 2.0 |
| Sales warehouse (`sql_data_warehouse_project`) | 12 MB | Bronze/silver/gold T-SQL warehouse, 15 SSIS packages, a Power BI report, six source CSVs (116,297 lines) | MIT. The CSVs match DataWithBaraa/sql-data-warehouse-project (MIT); credit it before publishing them, and see `demo-estate/LICENSES.md` |
| dbt-codegen integration tests | 0.2 MB | dbt models, seeds, sources and tests | Apache 2.0 |
| Dagster orders example (`dagster-example`) | 0.03 MB | Python orchestration (Dagster assets, schedules, a freshness check) driving 10 dbt models in DuckDB, plus a forecast | Apache 2.0 |
| WWI documentation wiki | 3.9 MB | Microsoft's WideWorldImporters documentation pages | CC BY 4.0 (MicrosoftDocs/sql-docs) |

`python scripts/fetch_demo_estate.py --backups` also downloads Microsoft's WideWorldImporters backups (about
170 MB). They are only needed to rebuild the WideWorldImporters database yourself with
`eai sandbox build --system wideworldimporters` (Docker and the `sqlserver` extra).

## Generated locally, not shared

The index (`data/index/`), the graph (`data/graph.db`), chat history, users and keys under `data/` are built or
created on each machine and are git-ignored. The synthetic scale-test estates come from
`python scripts/scale_test.py generate`.
