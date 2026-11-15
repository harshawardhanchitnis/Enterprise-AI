# New public sources: Shopizer, a sales warehouse project, and WideWorldImporters warehouse rows

Added on 15 November 2026 as reference material for retrieval, citations and the dependency graph.
The PetClinic and WideWorldImporters sources, the frozen golden set (62 cases) and their results are
unchanged. The new sources have their own cases in `eval/sources/`.

## 1. What was added

| System ID | Source | Pinned to | Licence | Files indexed |
|---|---|---|---|---|
| `shopizer` | [shopizer-ecommerce/shopizer](https://github.com/shopizer-ecommerce/shopizer): the orders feature | commit `6a4a0a65a3408ee8f62597b51d1b3aac24b77dee` | Apache 2.0 (`LICENSE.md`) | 50 Java files |
| `saleswarehouse` | [Anikalfa/sql_data_warehouse_project](https://github.com/Anikalfa/sql_data_warehouse_project) | commit `24772712c7200498601fdde77ddef15b4506cd1d` | MIT (`LICENSE`) | 6 SQL scripts, 15 SSIS packages, 1 `.pbix`, 2 documents |
| `wideworldimporters` (existing) | `WideWorldImportersDW-Full.bak` from Microsoft's release [wide-world-importers-v1.0](https://github.com/microsoft/sql-server-samples/releases/tag/wide-world-importers-v1.0) | SHA-256 `e2f4a37c2db3aa494ca8f7bee2f52372b3d2cceac2ec7e3aa3b140bd1e77bee5` (50,044,416 bytes) | MIT | not indexed: rows for the sandbox |

**Shopizer's pin.** You asked for tag `3.2.7`. Upstream has no such tag: `3.2.7` is a branch
(`refs/heads/3.2.7`). The pin is the commit that branch pointed to on 15 November 2026. The fetch script
checks out exactly that commit and fails otherwise.

**What of Shopizer is fetched** (sparse, 50 Java files): `OrderApi` and the four other order endpoints
(`sm-shop/.../store/api/v1/order`), both `OrderFacade` interfaces and implementations, `OrderService` and
the other order services with their implementations, the order repositories (Spring Data and custom), and
the `Order` entity with its parts (`sm-core-model/.../model/order`). Classes outside the orders feature
(`CustomerService`, `MerchantStore`, the populators) are not fetched, so calls to them end at the call.

**What of the warehouse project is indexed:** `scripts/**/*.sql` (source `dwh-sql`), the 15 original
packages in `ssis/DataWarehouse_ETL/*.dtsx` (`dwh-etl`), `power bi/Power Bi dashboard datawarehouse.pbix`
(`dwh-bi`), and `README.md` with `docs/data.catalog.md` (`dwh-docs`). The SSIS build copies under `obj/` and
`bin/` (19 files) are neither fetched nor indexed. The CSV files are fetched and **not indexed**.

### Provenance of the bundled CSV files (check before a submission)

The six files under `datasets/` are byte-identical (same Git blob hashes) to the files under
`01_datasets/` of [DataWithBaraa/sql-data-warehouse-project](https://github.com/DataWithBaraa/sql-data-warehouse-project)
(MIT, © 2024 Baraa Khatib Salkini; commit `aabd4928`). The pinned repository's licence names only its own
author and does not credit that project; one of its scripts still reads from a folder named
`sql-data-warehouse-project-main`. Where the tutorial's data came from is not stated and was not
established here. **Before a submission includes the files or their rows:** credit the DataWithBaraa
project and its MIT licence, and confirm the data's origin. Today the graph holds the files' names only.

## 2. How to reproduce

```bash
python scripts/fetch_demo_estate.py            # every repository; pinned ones at their commit
python scripts/fetch_demo_estate.py --backups  # both WideWorldImporters backups, checked by SHA-256
eai ingest                                     # passages, vectors and the graph
eai sources-eval graph                         # the traces below, no model
eai sandbox build --system wideworldimporters --warehouse   # needs Docker; adds the warehouse tables
python eval/sources/build_warehouse_cases.py   # reference SQL -> expected numbers
```

`data/repos/fetched.json` records each repository's resolved commit, licence and file count. Backups,
repositories, the sandbox and the indexes stay under `data/`, which is not in version control.

## 3. Shopizer: the order-list request, traced

Expected path, read from the source before the assistant was run:

1. `GET /api/v1/auth/orders` → `OrderApi.list(page, count, ...)` (`OrderApi.java:165-170`), for the signed-in
   customer; `GET /api/v1/private/orders/customers/{id}` → `OrderApi.list(id, start, count, ...)`
   (`OrderApi.java:112-117`), for an administrator.
2. Both call `OrderFacade.getReadableOrderList(store, customer, start, count, language)`
   (`OrderApi.java:141`, `:195`), implemented by `OrderFacadeImpl` (`@Service("orderFacade")`, `:923`).
3. That sets the customer ID on an `OrderCriteria` and calls its private overload
   `getReadableOrderList(criteria, store, language)` (`:1064`).
4. Which calls `OrderService.listByStore` (`OrderServiceImpl.java:557`), then `populateOrderList`.
5. Which calls `OrderRepository.listByStore` (declared in `OrderRepositoryCustom`, implemented in
   `OrderRepositoryImpl`): a JPQL query on `Order`, with `and o.customerId =:cid` (`:71`).
6. `Order` is mapped to the table `ORDERS`, `customerId` to `CUSTOMER_ID` (`Order.java:45`, `:70`).

What the graph missed at first, and what was fixed (each with a test in `tests/test_new_sources.py`):

| Gap | Effect | Fix |
|---|---|---|
| Overloaded methods shared one node | `OrderApi`'s three `list` methods were one method with three endpoints and the union of their calls | Each overload is its own node (`Class.name`, `Class.name~2`, ...); a call goes to the overload with its argument count, or to every candidate as *possible* when the count does not decide |
| No link from an interface method to its implementation | The walk stopped at `OrderFacade.getReadableOrderList` | New edge `implemented_by`, for interfaces only, by name and parameter count |
| A call to another overload of the same name was dropped as a self-call | `getReadableOrderList` (5 parameters) did not reach its private 3-parameter overload | Kept; only a true self-call is dropped |
| Names were matched across systems | Shopizer's `Order` entity (`ORDERS`) was mapped to WideWorldImporters' `Sales.Orders` | A name is matched only inside the system of the node that refers to it |

Effect on the existing sources: PetClinic's `Owner.getPet` (three overloads) and `VetRepository.findAll`
(two) became separate methods; 8 call edges to `getPet` are now *possible* where the argument count fits
two overloads. Nothing else changed. Signature challenge A is unchanged: 60 of 60, no false positive.

## 4. Sales warehouse: Total Sales, traced

The published PBIX was inspected directly (its data model and `Report/Layout`). The label is **Total Sales**.

1. **Visual.** Page *Sales Overview* has a card (`cardVisual`) whose only field is the measure
   `_All Measures.Total Sales`. The same measure is used by 11 other visuals, among them the pie chart
   *Sales Distribution by Country*. A table on *Supply Chain & Operational* (*Top 10 Orders by Sales*) does
   not use the measure: it sums `sales_amount` implicitly.
2. **Measure.** `Total Sales = SUM('gold fact_sales'[sales_amount])`.
3. **Model table.** `gold fact_sales` is `Sql.Database("BS-00978", "DataWarehouse_Dev")`, schema `gold`,
   item `fact_sales`.
4. **Gold.** View `gold.fact_sales`: `sd.sls_sales AS sales_amount` from `silver.crm_sales_details`
   (`gold/ddl.gold.sql:87`).
5. **Silver.** `silver.crm_sales_details.sls_sales`, loaded from `bronze.crm_sales_details`; recomputed as
   `sls_quantity * ABS(sls_price)` when null, not positive or inconsistent (`silver/proc_load_silver.sql:99-109`).
6. **Bronze.** `bronze.crm_sales_details`, loaded from `source_crm/sales_details.csv`
   (`BULK INSERT`, `bronze/ddl_bronze.sql:53`).
7. **ETL steps.** Two loaders exist for each step:
   - T-SQL: `bronze.load_bronze`, then `silver.load_silver`.
   - SSIS: `Load_CRM_SalesDetails.dtsx` (*Truncate crm_sales_details*, then the data flow
     *Load crm_sales_details* from the flat file `C:\Data\source_crm\sales_details.csv`) and
     `Load_Silver_SalesDetails.dtsx` (*Truncate silver_crm_sales_details*, then *Load Silver SalesDetails*,
     with the same recalculation as a derived column). `bronze_load_bronze.dtsx` and
     `silver_load_silver.dtsx` run the six packages of each layer; `master_load_all.dtsx` runs those two in
     order. No SSIS package loads the gold layer: the gold objects are views.

Gaps fixed (tests in `tests/test_new_sources.py`):

| Gap | Effect | Fix |
|---|---|---|
| A package was named by its object name | 12 of the 15 files are called `Package1` inside: 15 packages became 4 nodes, and *Execute Package* tasks pointed at nothing | A package is identified by its file name, as *Execute Package* tasks name it |
| Flat-file sources and `BULK INSERT` files were not in the graph | Lineage ended at the bronze table | A `file` node per input file, named by its folder and file (`source_crm/sales_details.csv`); the SSIS data flow and the T-SQL procedure read it |
| A column's lineage stopped at the column | Nothing upstream of `silver.crm_sales_details.sls_sales` | A table column's upstream is whatever writes its table, as *possible* (loaders are linked to tables, not columns) |
| A procedure that loads six tables read "everything" for each | Total Sales seemed to come from all six CSV files | The SQL connector records, per loading statement, what each written table is loaded from; the walk follows only that |
| A path in double quotes after `BULK INSERT` was read as a table name | A spurious source | Recognised as the file |

### Links that are not established (marked, not hidden)

- **Database name.** The scripts create the database `DataWarehouse`. The report and every SSIS package
  connect to `DataWarehouse_Dev` on a server named `BS-00978`. No source says they are the same database.
  The graph matches them by schema and object name and marks every such edge *possible*, with the name it
  was given (`named_database`). 17 report-to-view links and 33 package-to-table links (24 writes, 9 reads) are of this kind.
- **File location.** The SSIS package reads `C:\Data\source_crm\sales_details.csv`; the T-SQL procedure
  reads `C:\Users\BS00978\Documents\sql-data-warehouse-project-main\datasets\source_crm\sales_details.csv`;
  the repository holds `datasets/source_crm/sales_details.csv`. They are treated as one file because the
  folder and file name agree. That is an assumption.
- **Which loader ran.** T-SQL and SSIS both load bronze and silver. Which one filled the published report's
  data is not recorded anywhere.
- **Column level inside the loaders.** A loader is linked to the tables it reads and writes, not to single
  columns, so every step upstream of the silver column is *possible*.
- **The README's names.** It says `master_load_bronze.dtsx` and `master_load_silver.dtsx`, a `sql_agent`
  folder and `powerbi/sales_dashboard.pbix`. At the pinned commit the files are `bronze_load_bronze.dtsx`,
  `silver_load_silver.dtsx` and `power bi/Power Bi dashboard datawarehouse.pbix`, and there is no
  `sql_agent` folder. The SQL Server Agent job and its schedule are not in the repository.
- **The live report and the Tableau dashboard** linked from the README were not opened or checked.

## 5. WideWorldImporters: warehouse rows in the sandbox

The sandbox so far held the transactional database only. The same workflow now adds selected tables of
Microsoft's separate warehouse backup to the same read-only file:

- **Tables:** `Fact.Sale`, `Dimension.City`, `Dimension.Date` (config: `more_sandboxes[wideworldimporters].warehouse`).
- **Names stay distinct.** Transactional tables lose their schema (`Sales.Orders` is `Orders`,
  `Application.Cities` is `Cities`). Warehouse tables keep theirs in the name: `Fact.Sale` is `Fact_Sale`,
  `Dimension.City` is `Dimension_City`. A query may write `Fact.Sale`, `[Fact].[Sale]` or
  `WideWorldImportersDW.Fact.Sale`; the sandbox reads each as `Fact_Sale`. A warehouse table can never
  replace a transactional one: the build stops if a name is taken.
- **Recorded coverage.** The JSON beside the sandbox gets a `warehouse` section: the backup's SHA-256, each
  table's row count (checked against SQL Server's own count), and the first and last value of every date
  key column.
- **The agents' check** that a graph object exists in the sample database knows the warehouse tables by
  their prefixed names; other warehouse objects are still reported as "in the graph, not in the sandbox".

**Restored on 15 November 2026** (87 seconds; the container was removed afterwards). What the sandbox now
holds from the warehouse, as recorded in `data/sandbox/wideworldimporters.json`:

| Warehouse table | Sandbox table | Rows (equal to SQL Server's count) |
|---|---|---|
| `Fact.Sale` | `Fact_Sale` | 228,265 |
| `Dimension.City` | `Dimension_City` | 116,295 |
| `Dimension.Date` | `Dimension_Date` | 1,461 |

- **Date range:** invoice dates 2013-01-01 to 2016-05-31; delivery dates 2013-01-02 to 2016-05-31; the date
  dimension runs 2013-01-01 to 2016-12-31.
- **All rows** of the three tables were copied, not a sample. Every sale's city key has a row in the city
  dimension.
- **Not copied:** every other warehouse table (the other facts and dimensions, `Integration.*`). Questions
  about them have no rows to run on.
- **The city dimension keeps history:** 116,295 rows for about 38,000 cities, one per version. A total "by
  city" must group by the city's name and state, not by `City Key`.
- The transactional tables are unchanged (`Cities` 37,940 rows, `Orders` 73,595).

**Sales by city, verified.** Reference SQL (in `eval/sources/build_warehouse_cases.py`):

```sql
SELECT c.[City], c.[State Province], ROUND(SUM(s.[Total Excluding Tax]), 2) AS total
FROM Fact.Sale AS s JOIN Dimension.City AS c ON c.[City Key] = s.[City Key]
GROUP BY c.[City], c.[State Province] ORDER BY total DESC, c.[City] LIMIT 5
```

| City | Total excluding tax |
|---|---|
| Sinclair, Wyoming | 564,498.70 |
| Teutopolis, Illinois | 556,173.15 |
| East Fultonham, Ohio | 546,914.25 |
| Akhiok, Alaska | 542,733.20 |
| Cherry Grove Beach, South Carolina | 526,621.15 |

The same query run directly in SQLite, without the sandbox's translation, gives the same five rows. The
agent team's answer to case W-D1 (free chain, served by `gemini-3.5-flash-lite`, 6 model calls) states
these five cities and totals, cites the sandbox query result, and every number in it is in that result.
It gave the city names without their states.

## 6. Evaluation cases for the new sources

Kept apart from the frozen golden set, in the same format and scored by the same checker:

| File | Development (tuning allowed) | Held-out |
|---|---|---|
| `eval/sources/cases.jsonl` (from `build_cases.py`) | S01, S02 (Java tracing); D01, D02 (sales lineage, ETL order) | S03, S04, S05 (Java); D03, D04, D05 (lineage) |
| `eval/sources/warehouse_cases.jsonl` (from `build_warehouse_cases.py`) | W-D1 (sales by city) | W-H1 (2015 sales and line count), W-H2 (state with the highest profit), W-H3 (date range and row count) |

- Every expected fact was read from the source at the pinned commit before any run; each case lists the
  file and line.
- S01 and D01 are the two examples from the request. They and S02, D02 were used while the graph was being
  fixed, so they are development cases.
- The held-out cases were written from the source and have not been run through the assistant.
- S05 and D05 are questions the sources cannot answer (no SQL script for Shopizer's `ORDERS` table; no
  schedule for the SQL Server Agent job).
- As with the golden set, the held-out cases were written by AI reviewer A, which also made the fixes. The same
  caution applies: treat their results as an upper estimate.

`eai sources-eval graph` checks five traces on the graph without a model (section 8 has the results).
`eai sources-eval answers --cases sources --split dev` runs the assistant on the cases.

## 7. What remains

1. **Copy the sandbox to the main checkout.** The warehouse tables were added to the worktree's copy,
   `.worktrees/sources/data/sandbox/wideworldimporters.db` (with its `.json`). After the merge, copy both
   files to `data/sandbox/` in the main checkout, or run the restore there (87 seconds).
2. **Apply to the main checkout.** This work is in the worktree `.worktrees/sources` (branch
   `sources/shopizer-warehouse`), merged there with a snapshot of the main checkout's uncommitted state
   (section 9). Nothing is committed. Applying it to the main checkout is a separate step, to be done when
   nothing else is writing there; then run `python scripts/fetch_demo_estate.py` and `eai ingest`.
3. **Held-out cases** for the new sources have not been run.
4. **CSV provenance** (section 1) before any submission that includes the files or their rows.

## 8. Results on 15 November 2026

**Ingestion** (worktree, all 14 sources): 3,120 graph nodes and 6,377 edges. Of these, `shopizer` has 709
nodes and 1,703 edges (23 endpoints, 410 methods, 52 `implemented_by` links), and `saleswarehouse` has 359
nodes and 587 edges (15 packages, 12 data flows, 12 measures, 117 visuals, 6 input files). No edge joins
two different systems.

**Graph traces, no model** (`eai sources-eval graph`): 5 of 5 hold.

| Trace | Reached | Note |
|---|---|---|
| Shopizer: `GET /api/v1/auth/orders` down to `OrderRepositoryImpl.listByStore` | 8 of 8, all verified | does not reach the administrator's overload or any WideWorldImporters table |
| Shopizer: `PUT /api/v1/private/orders/{id}/status` to `addOrderStatusHistory` | 3 of 3 | |
| Total Sales measure down to `source_crm/sales_details.csv` | 9 of 9; 8 steps *possible* | does not reach the other five input files |
| Total Sales is used by the card on *Sales Overview* | 1 of 1 | |
| `master_load_all` runs the two layer packages and their children | 4 of 4 | |

**Regression:** 307 tests pass (11 new); the linter is clean; signature challenge A is unchanged at 60 of
60 with no false positive. Signature challenge B and the golden set were not run again.

**Live answers, development cases, agent team** (`eai sources-eval answers --cases sources --split dev`,
free chain `gemini-3.6-flash, gemini-3.5-flash-lite`; almost every call was served by the lighter model):

| Case | Checker | What the answer did |
|---|---|---|
| S01 Which endpoint lists a customer's orders, and which methods does it call? | fails: 4 of 7 facts | Named both endpoints, `OrderApi.list`, the customer lookup and `orderFacade.getReadableOrderList`, citing `OrderApi.java`. It stopped at the facade: no `listByStore`, service or repository, although the graph holds them |
| S02 Another customer's order | passes | 404 from `OrderApi.getOrder`, cited |
| D01 How is Total Sales calculated, and what feeds it? | fails: 8 of 9 facts | Measure, gold view, silver table, bronze table, `sales_details.csv` and `Load_CRM_SalesDetails.dtsx`, cited to the PBIX, the gold script and the package. It left out the silver load step |
| D02 What `master_load_all.dtsx` runs | passes | Both packages in order, cited |

So the two examples from the request are answered correctly as far as they go and cite the right files,
but neither is complete: the team did not follow the graph to the end of either path. That is a limit of
the planning and of the light model, not of the graph, and it was not tuned here.

**Warehouse number, development case W-D1:** passes; the five cities and totals equal the reference SQL's
(section 5). The held-out cases (S03 to S05, D03 to D05, W-H1 to W-H3) were not run.

## 9. Integration with the work in the main checkout (snapshot of 15 November 2026, 16:31 IST)

While this work was done, the main checkout (`phase1/completion`, uncommitted) gained CommerceOps and the
connectors and services described in `docs/estate-operations.md` (SQL
Server Agent, Python, PowerShell, SSIS column mappings, Power BI workspaces, quality checks, metrics, the
lineage view). The main checkout was only read. Its uncommitted state was copied into this worktree and
merged with the new-source changes there:

- **Merge:** 44 changed files and 54 new files from the main checkout; 3 overlapping regions, each kept
  from both sides (`sandbox.py` imports, `ssis.py` imports, and in `build.py` the package-reference rule
  beside the overload rule). No file of the main checkout's state was dropped or replaced.
- **Tests:** 342 pass, 1 skipped (the optional classifier test): the main checkout's suite and the 14 tests
  for the new sources, together. The linter is clean.
- **Graph, merged code, all sources:** 3,222 nodes and 6,567 edges. Every node of the main checkout's graph
  (2,146 nodes) is in it. CommerceOps (102 nodes) and the WideWorldImporters sources are identical edge for
  edge. The only difference on shared sources is PetClinic's overloaded `Owner.getPet` and
  `VetRepository.findAll`: 11 call edges became 24 (section 3).
- **Still true on the merged code:** the five traces of section 8 hold, and signature challenge A is 60 of
  60 with no false positive.
- **Identities kept apart:** five systems (`petclinic`, `wideworldimporters`, `commerceops`, `shopizer`,
  `saleswarehouse`); no edge joins two of them. CommerceOps' synthetic data is not mixed with the public
  rows: the WideWorldImporters sandbox holds only rows restored from Microsoft's two backups.

**Not done, and not verified, in the merged state:**
- The passages and vectors in the worktree were built before the merge; only the graph was rebuilt after it.
  A full `eai ingest` is needed once the merge is in the main checkout.
- The new sources were not checked in the web app (estate overview, lineage view, chat diagrams), in the
  quality checks, or as configured business metrics. No metric definition was added for the warehouse rows.
- The frontend build and the browser checks were not run here.
- The main checkout may have changed after the snapshot; compare before applying.

**Evaluation.** The completed E1, E2 and E4 results (local Qwen model, three repeats) describe the corpus and
tools they ran on and are not changed by this work: their files were not touched. They do not cover
Shopizer, the sales warehouse project, the warehouse rows, or the changed PetClinic call edges. A new
evaluation is needed for those; the cases for it are the ones in `eval/sources/`, with a fresh snapshot of
the corpus (the counts above) recorded beside any result. Note that E2 now names the security comparison;
the retrieval comparison is `retrieval`.

## 10. Applied to the main checkout (15 November 2026, about 17:00 IST)

The merged result of section 9 was copied into the main checkout after confirming it had not changed since
the snapshot: 17 files changed, 8 files added, nothing deleted. Still uncommitted. Then, in the main checkout:

- 342 tests pass, 1 skipped; the linter is clean.
- Both repositories were fetched at their pinned commits; both backups match their SHA-256.
- A full ingestion: 1,307 passages, 3,222 graph nodes, 6,567 edges (before: 732, 2,146 and 4,264).
- The five traces of section 8 hold; signature challenge A is 60 of 60 with no false positive.
- The sandbox with the warehouse tables replaced `data/sandbox/wideworldimporters.db`; the earlier file is
  kept beside it as `wideworldimporters.before-warehouse.db`. The sales-by-city reference query returns the
  five rows of section 5 there.

The points listed as "not done, and not verified" in section 9 still stand, except the full ingestion.
The earlier checkpoint figures in `docs/estate-operations.md` describe the index before this ingestion.

## 11. Follow-up verification in the main checkout (15 November 2026)

The merge was subsequently committed as `3fac814`. Sections 7–10 above are historical snapshots of the
integration process. Current follow-up results, fixes, new-source answer evaluations and remaining limits
are recorded in [new-sources-validation.md](new-sources-validation.md).

The merged-source and CommerceOps browser checks now pass. Shopizer's empty overview and missing
warehouse schema row counts were fixed. The obsolete new-source answer-runner call was repaired; a
separate local-model assessment was recorded without altering historical E1/E2/E4 artifacts. Full
source paths exist in the graph, but complete chat explanations remain unreliable. The separate
assessment has now completed all three repeats: 5/18 source and 3/9 warehouse answers pass the frozen
checklist. The linked report distinguishes wording limits from genuine answer errors. No WWI warehouse
metric/quality pack or external Power BI verification is claimed.

## 12. Warehouse contracts and answer reliability

Four WWI warehouse metrics and eight quality rules are now implemented. Supported calendar-year/top-N
state/province-profit questions execute approved SQL without model-generated SQL, and exhausted source
verification withholds the failed draft. The source inspector, parser and schema/foreign-key linking
have been strengthened. Current tests, versioned model results and their limits are in
[accuracy-improvements.md](accuracy-improvements.md). Earlier results above remain historical checkpoints.

## 13. dbt lineage and WideWorldImporters wiki

16 November 2026. Implementation and verification ran in the `sources/dbt-wiki` worktree from
`d761b89`. The fetcher verifies both exact revisions and records the fetched files and licence paths
in `data/repos/fetched.json`.

| System | Repository and pin | Licence | Fetched and indexed | Graph addition |
|---|---|---|---|---|
| `codegendbt` | [dbt Labs codegen integration project](https://github.com/dbt-labs/dbt-codegen/tree/ec19358e76edf09db8ab1a11d69fa3140c6c08d4/integration_tests), `ec19358e76edf09db8ab1a11d69fa3140c6c08d4` | Apache 2.0 | 43 files fetched including the licence. 42 indexed inputs comprise the project file, eight SQL models, two YAML property files, 28 SQL tests, and three CSV seed headers. | 46 passages, 60 nodes, 57 edges |
| `wwiwiki` | [Microsoft SQL Docs](https://github.com/MicrosoftDocs/sql-docs/tree/b2c0f105ac46c2886471d04548b55bdc2d7409e4/docs/samples), `b2c0f105ac46c2886471d04548b55bdc2d7409e4` | CC BY 4.0 | 10 files fetched including the licence. Nine sample pages indexed cover the overview, OLTP and DW catalogs, installation, features, ETL workflow, and sample-data generation. | 79 passages, 88 nodes, 204 edges |

The combined index has **1,450 passages, 3,400 nodes, and 6,902 edges**. The baseline from the same
fetched repositories has 1,325 passages, 3,252 nodes, and 6,641 edges. The comparison checks the IDs of
existing nodes and the endpoints, types, and confidence of existing edges. New edge evidence resolves to
indexed passages. Seed values stay in the downloaded CSVs under ignored `data/`.

### What the graph verifies

- **dbt.** Eight verified model-level dependencies include
  `child_model → model_data_a → data__a_relation` and `model_from_source → source(...)`. Six verified
  column edges trace `col_a` and `col_b` through the first chain and `my_integer_col` and `my_bool_col`
  to declared source columns through the second. There are 24 verified test dependencies and 18
  containment edges. `model_struct → data__campaign_analytics` is possible because it occurs in
  adapter-dependent Jinja branches. Generic YAML tests link to their declared model, source, or column.
  The integration tests assert the source/test paths against the fetched project and check ambiguous
  joins and templated references with fixtures. The connector uses static SQL and YAML, and leaves
  unresolved Jinja, package/version references, and ambiguous columns without inferred lineage.
- **Wiki.** 76 mentions match a unique canonical graph name or an exact schema-qualified SQL
  identifier, and 49 are possible shorthand matches. The 79 containment edges link pages to sections.
  For example, the DW catalog's Sale row links `Sales.InvoiceLines` to the OLTP table as verified,
  and the heading plus bare name `Sale` links to `Fact.Sale` as possible. Mention edges record the
  original case, line number, and passage ID. Lookups are restricted to the WideWorldImporters estate,
  and ambiguous or unrelated matches are omitted. Mention edges describe what the documentation names.

### Tests and answer scores

The full suite passed **392 tests**, with the optional classifier test skipped. Ruff passed and the
five existing new-source graph scenarios passed. The final suite used a temporary directory inside the
worktree. The initial targeted invocation used pytest's default OS temporary directory for fixtures.

The C2 agent team used local `qwen3.5:9b` with model digest
`56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90`.
The case files in `eval/sources/dbt_wiki/` were written from pinned source files before running the
assistant. Each source has two development questions and three distinct held-out questions with
file-and-line evidence. The completed evaluation used the existing Ollama listener and a 4,096-token
application context setting. The listener reported a 16,384-token loaded context at the start of the
completed held-out run.

| Source | Development | Held-out repeat 1 | Repeat 2 | Repeat 3 | Total |
|---|---:|---:|---:|---:|---:|
| dbt | 1/2 | 3/3 | 3/3 | 3/3 | 9/9 |
| Wiki | 1/2 | 2/3 | 3/3 | 3/3 | 8/9 |

Each passing answer also passed the application verifier. Development misses omitted the root dbt
seed and the warehouse's star schema. In held-out repeat 1 the Sale answer drifted to the other sales
warehouse instead of using the Microsoft catalog. All 18 answers in the completed run received scores.
Earlier attempts encountered a model timeout and a listener loss. The interrupted held-out run is
recorded alongside the complete three-repeat run. The complete runs checked code, case, and corpus
hashes at each step. Raw answers, snapshots, graph counts, and test XML were written to
`data/model-evaluation/` in the branch's worktree; since the merge they are kept in the main checkout under
`data/model-evaluation/dbt-wiki-branch/` (git-ignored, like all run files).

### Shared file additions

- `config/settings.yaml` adds two source declarations with file patterns and distinct system names.
- `src/eai/ingest/pipeline.py` adds connector imports and selects dbt parsing by project marker and wiki
  parsing for the configured docs source. Both use the existing ingestion and redaction loop.
- `src/eai/graph/build.py` invokes the dbt and wiki linkers after the existing graph passes.
- `src/eai/agents/context.py` has zero changes. The existing source-scope logic recognises both systems
  from configuration.

With the project environment active and local Ollama serving the pinned model, run from the worktree:

```powershell
python scripts/fetch_demo_estate.py
python -m eai.cli ingest
python -m pytest --basetemp data/pytest-dbt-wiki
python eval/sources/dbt_wiki/run.py dev --out data/model-evaluation/new-dev
python eval/sources/dbt_wiki/run.py heldout --out data/model-evaluation/new-heldout
```

### Merged with the accuracy work (17 November 2026)

`sources/dbt-wiki` was merged into `phase1/completion` after `accuracy/answers` (merge `d4b4501`, no
conflicts; the shared files were additions only on this side and untouched on the other). The two
repositories were fetched again in the main checkout at the same pins, and the index was rebuilt with
every source: 1,644 passages, 3,400 nodes and 6,902 edges. The runner now also accepts the 16,384-token
context that the local server uses since the accuracy work (`scripts/start_local_model.ps1`).

On the merged code (`4de0580`), local `qwen3.5:9b` with that context, the dbt and wiki held-out cases
passed **18 of 18** over three repeats, every answer also approved by the verifier
(`data/model-evaluation/merged-heldout-16k/summary.json`; inputs unchanged during the run). The earlier
miss (the Sale fact question answered from the wrong warehouse) did not recur. 401 tests pass, one is
skipped, and Ruff passes.

## 14. Dagster orders example (23 November 2026)

**Why this source.** Every other estate is SQL Server, Java, SSIS, Power BI or a dbt fixture. Dagster's
`assets_dbt_python` example adds a kind of pipeline none of them has: Python orchestration (Dagster assets,
jobs, schedules and a freshness check) that makes raw data, runs dbt models in DuckDB and fits a forecast from
a dbt model's output. It was added to test whether the system generalises beyond the estates it was tuned on,
before any accuracy work uses it.

| System | Source and pin | Licence | Fetched and indexed | Index result |
|---|---|---|---|---|
| `dagster` | [dagster-io/dagster `examples/assets_dbt_python`](https://github.com/dagster-io/dagster/tree/939bd1ea940e326044090aa4f25b79962c9c3fd4/examples/assets_dbt_python), `939bd1ea940e326044090aa4f25b79962c9c3fd4` | Apache 2.0 | 31 files fetched (sparse, partial clone; the lock file is left out). Indexed: 8 Python files and the README (`dagster-example`), the dbt project file, 10 models, 2 YAML files and the dbt README (`dagster-dbt`), and the guide `demo-estate/guides/dagster.md` | 10 dbt models, 3 dbt sources and 36 columns; 12 model links and 25 column links, all verified. Whole index after the addition: 2,440 passages, 4,527 nodes, 8,597 edges |

**Two sources, one system.** The dbt reader starts at the folder that holds `dbt_project.yml`, and in this
example that folder sits one level below the Python package. Registered as one source, the dbt SQL was indexed
as plain files with no `ref()` or `source()` links; registered as `dagster-dbt` with its own path, every link
resolved. A nested dbt project in a company repository needs the same split until the reader looks for
`dbt_project.yml` below the source root.

**Not linked in the graph.** The Python half (which Dagster asset feeds which dbt source, and which dbt model
feeds the forecast) is indexed as code passages, not graph edges: `AssetIn`, `key_prefix` and
`get_asset_key_for_model` are not parsed. Questions about that half rely on search and the cited code.

**Guide.** `demo-estate/guides/dagster.md`, written and checked against the pinned files.
It records traps found by reading the SQL: `date` in `orders_cleaned` is
the day of the month (1 to 31) although `schema.yml` calls it a timestamp, so the daily summaries and the
forecast group different months together; test users are dropped from users but not from orders.

**No questions yet.** No golden case uses this system. New held-out questions about it should be written and
frozen before any change is tuned on it.
