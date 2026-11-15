# Estate lineage and operations

The CommerceOps sample connects SQL Server Agent jobs, Python file producers, SSIS steps, a seeded warehouse, quality checks, and two report definitions that share one Power BI model. It extends the assistant's existing graph, search, chat and read-only data services.

**Checkpoint scope:** the 331-test and 732-passage/2,146-node/4,264-edge figures below describe the earlier
CommerceOps checkpoint. The merged Shopizer/warehouse index and current regression/browser/answer
results are in [new-sources-validation.md](new-sources-validation.md).

## Run the sample

From the repository root, with the existing environment installed, run:

```powershell
eai sandbox build --system commerceops
eai ingest
eai serve
```

Start the existing web client with `npm run dev` from `apps/web`, or use the existing Compose setup. The container entrypoint builds the CommerceOps sample database on first start. Existing Docker volumes need `EAI_REINDEX=1` to pick up the new sources. Stop any API that holds embedded Qdrant before ingestion.

The sample loads six landed rows, retains three valid orders and computes 32,000 USD cents of net revenue. The 13 November 2026 slice is 5,000 cents. Rebuilding is repeatable. The builder writes a unique temporary database and replaces the current file only after every script succeeds.

1. Open **Estate lineage**. Choose `commerceops` and select **Revenue Review**, then **Trace this asset**.
2. Follow its shared semantic model, Power Query rename, measure and visual, reporting view, warehouse columns, SSIS steps and job schedule. Select an asset and open its source evidence.
3. Switch to **Affected reports**, starting from `commerceops.dbo.landing_orders.tax_cents`, to reach both workspace report definitions. Use **Impact map** for the existing schema-break analysis. The operational trace includes data movement as well.
4. Download Mermaid or JSON for the displayed graph.
5. Open **Data**, choose **Net revenue**, and run the whole metric or an inclusive date range. The service executes a versioned query and shows its definition, units, SQL and rows.
6. Run **Data quality and job history**. The landed duplicate, missing refund and unknown customer checks fail. Warehouse duplicate checks pass. The sample's last successful recorded run is 53 hours old at its declared snapshot time.
7. In **Ask**, search for `Commerce warehouse load`. Expand **Trace a cited source** below the answer to open an inline diagram.

All commerce records, workspace IDs and recorded job runs are synthetic. The historical failed run is a fixture. The local SQLite database is built independently from seed/load SQL. The SSIS file is an indexed package example. It is not executed by the local sample runner. Arbitrary Python source files are parsed without importing or running them.

The overview now groups assets by configured system or Power BI workspace, and filters to a selected workspace. Shared model definitions can appear in both consuming workspaces. A focused trace shows relationships across groups. Source evidence distinguishes an imported definition from a reference to an external asset.

The arrival manifest deliberately expects one more distinct order than arrived on 13 November. This check also fails. Quality results show their actual execution time, potentially affected reports, and linked runbooks/glossary entries. Report impact is a conservative dependency warning; filtered invalid rows do not prove that a report total is wrong. Truncated traces and missing linked assets are reported explicitly.

## Supported source contracts

The configured `commerceops` source demonstrates these input types. Add the relevant include patterns to the existing versioned settings when connecting another approved estate.

| Input | Parsed behaviour |
|---|---|
| `sqlagent/Jobs/*.sql` or `*.job.sql` | Jobs, enabled state, steps, inline SQL reads/writes/procedure calls, schedules, and referenced SSIS packages. Shared schedule attachment and standard exported job-ID variables are supported. |
| `*.py` | Module/class/function evidence, literal SQL and pandas reads/writes, static rename/merge mappings, files, HTTP paths and pyodbc/pymssql/psycopg/sqlite connection metadata. |
| `*.ps1`, `*.psm1` | Citable script text including help, parameters and source beyond the initial excerpt. Scripts are never run; PowerShell dependency inference is not implemented. |
| `*.dtsx` and sibling `*.conmgr` | Existing SSIS task/control-flow parsing, direct column mappings, parsed SQL projections, expression input IDs and supported lookup references. |
| `*.tmdl`, `definition.pbir`, `*.pbix` | Existing model, DAX and visual references, plus static Power Query rename steps on supported source chains. |
| `*.powerbi.json` | Workspace scanner inventories with workspace/report/dataset IDs. Optional `localModel` and `localReport` properties bind cloud IDs to local definitions. |
| `**/Connections.json` | Legacy export folders such as workspace/report/src/Connections.json. RemoteArtifacts link shared models, while imported/local exports retain workspace/report context. Folder-based bindings are marked possible. |
| `*.operations.json` | Validated metric definitions, supported joins, SQL checks, freshness targets, recorded outcomes and explicit runbook/glossary-to-asset links. Each note references a relative Markdown document. |

File/folder metadata, configured database names and local-to-cloud bindings determine source identity. Review those settings when adding another database. A static parse does not establish that a runtime connection succeeded.

### Business definitions and checks

`retail.operations.json` defines the sample metrics and operational checks. Each metric includes a description, units, an executable SELECT, exact supported question aliases and graph assets. Additional questions go through the existing SQL writer, which receives the available business definitions and vetted joins.

Date-filtered metric execution requires a declared `period_column` and the `/*period*/` insertion marker in the query. The API validates ISO dates and rejects reversed ranges. It does not silently drop extra free-text filters. Quality check queries must return one integer. Every query goes through the existing SELECT-only sandbox, row cap and timeout.

Freshness uses the latest successful run at the exported snapshot's `observed_at`, or the current time when that field is absent. A later failure does not erase the earlier success. Unknown history stays unknown. The UI labels simulated history and displays the timestamp used.

Define operational notes in `runbooks` and `glossary` dictionaries in the catalogue. Each entry has `title`, `description`, `document` (relative Markdown path) and `assets` (exact graph IDs). Ingestion links the note to its document and assets. Quality results include matching notes and downstream reports. Checks execute on request; there is no automatic email/notification delivery service or persistent history of quality executions.

## Read-only metadata exports

These adapters collect metadata and produce files for ingestion. The assistant's application tools preserve their existing permission and approval boundaries.

### SQL Server Agent

Install the repository's existing SQL Server extra and provide connection credentials through environment variables:

```powershell
pip install -e ".[sqlserver]"
python scripts/export_sql_agent_metadata.py --server localhost --system commerceops --timezone Asia/Kolkata --job "Commerce warehouse load" --out data/exports/commerce-jobs
```

The script reads selected job names from msdb with parameterized queries. Set `SQL_AGENT_USER` and `SQL_AGENT_PASSWORD` for the selected connection. It emits job definitions and a recorded-history operations catalogue. Match the configured source name for the job and history exports so their graph IDs meet. Freshness targets in the export default to 24 hours and should be adjusted to each job's actual target. The timezone argument describes SQL Server Agent's history clock.

### Power BI

```powershell
python scripts/export_powerbi_metadata.py WORKSPACE_UUID --out data/exports/tenant.powerbi.json
```

Set `POWERBI_METADATA_TOKEN` to a metadata-scanning token. The adapter starts a scan, polls it, fetches successful results, restricts the output to the requested workspace IDs, and preserves only the inventory fields used by the graph. Add local report/model bindings when cloud IDs correspond to local definitions.

Tenant permissions and scanner configuration come from the account. The implementation was tested with mocked HTTP responses. A real tenant export still needs verification with the user's account. See [Microsoft's scanner request](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-post-workspace-info) and [scan result reference](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-get-scan-result).

### Power BI Desktop

The two new PBIP files share `CommerceSales.SemanticModel`. The model imports `CommerceOps.dbo.v_daily_sales` on a local SQL Server instance. To prepare a new empty local demo database, run the supplied SQLCMD script from `demo-estate/commerce`:

```powershell
sqlcmd -S localhost -E -b -i powerbi/prepare-sql-server.sql
```

The script stops if CommerceOps already exists. Open each PBIP in Desktop, set the local server if necessary, refresh, and compare the card with the sample query. Desktop opening/refresh and deployment into real shared workspaces remain integration checks. The local UI and parser tests use the files and synthetic workspace inventory directly. [Power BI project documentation](https://learn.microsoft.com/en-us/power-bi/developer/projects/projects-overview)

## API and tool entry points

- `GET /api/graph/estate` lists major assets, filters by system/type, and reports truncation.
- `GET /api/graph/trace?id=...&direction=upstream|downstream` returns a bounded operational trace with evidence.
- The existing **knowledge-graph** MCP server exposes the same path as `trace_lineage`. Read specialists and the single-agent baseline can call it through the existing permission/budget/audit hooks.
- `GET /api/data/metrics` lists available business definitions.
- `POST /api/data/ask` accepts optional `metric`, `period_start` and `period_end`.
- `GET /api/data/quality?system=...` runs configured checks and reports recorded history/freshness. The existing data role is required.

## Verification and scope

The complete test suite passed **331 tests with one opt-in classifier test skipped** on 15 November 2026. Thirty-three commerce tests cover the graph, workspace groups/shared models, executable source links, metric dates, missing rows and other quality failures, linked knowledge, Python connections/transformations, SSIS lookup/derived columns in non-execution XML order, PowerShell text, job exports and failed/forbidden/timed-out Power BI scans. Ten independently specified accounting scenarios cover tax, refunds, replay replacement, invalid latest versions, missing values, unknown customers, fully refunded/zero orders, negative values, empty inputs and large integer amounts.

The warehouse and all ten accounting scenarios also passed against a **real local SQL Server 2022 Developer engine** in a temporary container. All five quality queries matched expected results. A real T-SQL Agent job ran successfully; the read-only exporter preserved its schedule, dependency and actual completion history. Testing exposed and fixed SQL Server integer overflow by storing money as BIGINT cents. The container was removed. This establishes local engine integration, not access to a customer SQL Server or SSIS runtime execution.

Browser verification passed for workspace grouping/filtering, execution timestamps, both affected reports, linked runbook evidence and the 5,000-cent date-filtered metric. The production web build and Ruff lint passed. Evidence files are in `data/verification/`: `estate-suite.xml`, `sql-server-estate.json`, `browser-estate.json`, `powerbi-projects.json` and browser screenshots.

All **32 JSON definitions across three PBIP projects** passed the published Microsoft schemas, local report/model bindings were checked, and supported TMDL files parsed. The PBIP schema URL and required report theme field were corrected in ClinicOperations. Opening and refreshing all three projects in Desktop remains unverified. Power BI Desktop is not installed on this machine and no Power BI metadata token was configured during this run. Mock scanner responses verify contract/error handling, not account permissions or real Service behaviour.

Reproduce the engine and project-file checks with the optional verification dependencies:

```powershell
pip install -e ".[verification]"
python scripts/verify_sql_server_estate.py --out data/verification/sql-server-estate.json
python scripts/verify_powerbi_projects.py --out data/verification/powerbi-projects.json
pytest --junitxml=data/verification/estate-suite.xml
```

The SQL Server check requires Docker and a locally cached SQL Server Developer image; it creates only uniquely named disposable containers. The Power BI schema checker caches published schemas and supports `--offline` after the first run. Neither reports Desktop refresh as passed.

For browser assertions, `scripts/serve_estate_verification.py` starts the existing application and built web client with isolated synthetic data on loopback, no LLM and authentication disabled only in that test configuration. It leaves the main application's settings/data untouched. Build the web client, start the helper, then run the browser assertions in a second terminal:

```powershell
python scripts/serve_estate_verification.py
# Second terminal, repository root:
npm install --prefix apps/web --no-save --package-lock=false playwright-core
node scripts/verify_estate_browser.cjs
```

Since 17 November 2026 the scripts drive the Angular web app (sidebar pages instead of tabs); both passed that day ([frontend.md](frontend.md)). Chrome is required; `CHROME_EXECUTABLE` selects its path and `EAI_VERIFY_URL` selects the local verification URL (default port 18741). Stop the helper when finished. Each helper invocation creates a new directory under `data/verification/`, separate from the main index. This is a test configuration of the application, not another product.

The rebuilt main application index contains 732 passages, 2,146 nodes and 4,264 edges. A subsequent evidence check found valid indexed evidence for all 330 overview assets and all overview edges. The rebuilt sample database reports the four intentionally failing input checks and the passing warehouse uniqueness check; each identifies both potentially affected reports. See `data/verification/corpus-evidence.json`.

Some SQL, Python and Power Query constructs can only be resolved at runtime. Dynamic SQL and file/API paths stay unresolved or possible. Unsupported in-place Python changes drop column mappings. The graph supports selected SQL projections, direct SSIS mappings and supported expressions, static pandas rename/merge and M rename chains. It is not an interpreter for arbitrary ETL or DAX.

The new source estate and MCP tool change the runtime corpus/tool inventory. Existing frozen evaluation artifacts describe their recorded configuration. Reindex and record a new corpus/tool snapshot before comparing fresh runs.
