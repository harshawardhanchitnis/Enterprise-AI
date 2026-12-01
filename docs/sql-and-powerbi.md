# SQL and Power BI work

The 30 evaluation questions were frozen in commit `d21fca4` before feature work. The file is
`eval/sql_powerbi_heldout.jsonl`.

## Compute a Power BI measure on the SQLite sample

`POST /api/powerbi/measure` takes a system, model and measure. Chat can also select a named measure for
calculation. It shows the stored DAX, the checked SQL and the resulting value. The API checks the data role.

The compiler (`src/eai/powerbi_dax.py`) reuses model and column lineage from `powerbi_model.py`, declared
snapshot bindings from `snapshots.py` and the Data service's existing query validator and number tracing. It
uses a direct SQL projection or an explicitly bound export. It follows unique, active many-to-one paths for
slicers. It supports the sample aggregates, CALCULATE on a single column, DIVIDE, measure references, and
AVERAGEX over one VALUES column with a measure expression. An empty COUNTROWS or DISTINCTCOUNT returns BLANK.
Unsupported syntax, relationships and mappings return a reason. Missing or unknown slicers also return a reason.

All 29 authored measures in the Cedarline (20), ClinicOperations (8) and CommerceSales (1) models ran on the full
snapshot. All seven Cedarline values recorded in `Validation.json` and the CommerceOps operations metric matched
independent values. The two WWI PBIX models have no indexed authored DAX measures. Their visual aggregations are
outside this compiler.

The 12 measures in `Power Bi dashboard datawarehouse.pbix` were refused because the `saleswarehouse` system has
no configured SQLite sandbox: `Total Orders`, `Total Sales`, `Total Units`, `AOV`, `Total Cost`, `Total Profit`,
`Profit Margin`, `Total Maintenance Cost`, `Avg Revenue per Customer`, `Avg Shipping Time`, `On-Time Delivery Rate`
and `Fulfillment Days`.

This is a subset of the DAX engine. It does not run arbitrary Power Query code or infer a missing SQL mapping.
Relationship paths with bidirectional filters or ambiguous routes are outside its scope. SQLite text comparison
uses ASCII case-insensitive matching for simple string predicates. The Power BI formatting string is used to
identify percentages. Other formatting stays as a plain numeric value.

References: [COUNTROWS](https://learn.microsoft.com/dax/countrows-function-dax) and
[CALCULATE](https://learn.microsoft.com/en-us/dax/calculate-function-dax/).


## Review a SELECT in chat

`POST /api/sql/review` and the chat recognize a pasted SELECT for review. The checker (`src/eai/sql_review.py`)
uses the indexed SQL schema, declared keys, the system guide and a named measure's simple aggregate shape. It
checks table and column names, measures fan-out in an available sandbox, and can propose a distinct count, a
documented status filter, a cents-to-dollars conversion or a full-month upper bound. It can remove a redundant
self-join when the sandbox proves it joins the same non-null key and the other copy is unused. With a sandbox it
shows both checked results and a difference where comparable. Each query goes through the existing validator
before it runs. Without a sandbox, the review gives static findings and skips execution.

The checker has a limited set of repairs. It leaves ambiguous intent and joins in place for review. It cannot
establish arbitrary business equivalence or compare a numeric difference across units. The API records a refusal
if the original or the correction fails the existing validator.


## Trace a proposed column change

`POST /api/graph/column-impact` takes a qualified column name, an ALTER TABLE drop or rename, or a complete
replacement view definition. It can read the after side of a unified diff when that side contains the full
definition. Chat and the Impact map use the same checker (`src/eai/column_impact.py`). It compares view outputs
with the indexed definition and follows the existing graph into view columns, routine statements, model columns,
measures, visuals and report pages. Each result carries its source location and a confirmed or possible label.
The checker treats the SQL as text.

A possible result may come from a token scan, a table-level dependency or a declared snapshot binding. The
checker cannot prove dynamic SQL or analyze a partial diff that omits the view definition. It follows the
indexed graph to depth 12. PBIX files have binary locations and no text line numbers.


## Review a Power BI model

`GET /api/powerbi/model-review` and the BI workspace's Review model panel use `src/eai/powerbi_review.py`.
The checker displays declared relationship cardinalities, active state and filter direction. It flags multiple
active paths, many-to-many or bidirectional links, inactive links, unmarked calendar tables, missing formats
where the reader exposes them, unused fields, unresolved visual references and unresolved indexed SQL sources.
It compares each bound embedded CSV with its export as a multiset, preserving duplicates. File locations come
from parsed definitions. A PBIX finding has a binary file location when the format has no text line numbers.

Unused means no indexed measure or visual directly refers to a field. It can still serve a relationship or an
unindexed report. An unresolved SQL source may be absent from this index even if it exists in a deployed database.
The review covers the model metadata exposed by the local parsers. Unsupported partitions and missing export files
produce an unverified result.


## Reconcile Power BI with SQL

`POST /api/powerbi/reconcile` and the chat compare one measure over the full snapshot. The reconciliation tool
(`src/eai/powerbi_reconcile.py`) decodes the embedded TMDL CSV and uses the same checked SELECT over its
typed rows. A registered counterpart in an operations file supplies independent SQL. Otherwise the translated
query over the bound SQL reporting view is the counterpart.

All 20 Cedarline measures matched between the embedded rows and the sandbox. The nine bound imports also
matched their exports in the model review. The eight ClinicOperations measures and CommerceSales net revenue
agreed with their registered SQL definitions. Their model files specify external database imports and supply no
bound embedded rows, so their results are SQL-only checks. An unavailable snapshot stays distinct from a match
or mismatch. A test changes one imported value and verifies that both numbers and the difference are returned.

This check exercises the stored snapshot, the documented SQL and the local sandbox. It does not refresh a report
or connect to Power BI Service. The reconciliation applies to the full snapshot. Measure calculation handles
supported slicers separately.


## Test gates

| Feature | Python | Web tests | Ruff | Production build |
|---|---:|---:|---|---|
| Measure calculation | 481 passed, 1 opt-in skip | 35 passed | Passed | Passed |
| SQL review | 483 passed, 1 opt-in skip | 35 passed | Passed | Passed |
| Column change impact | 485 passed, 1 opt-in skip | 35 passed | Passed | Passed |
| Model review | 488 passed, 1 opt-in skip | 35 passed | Passed | Passed |
| Reconciliation | 489 passed, 1 opt-in skip | 35 passed | Passed | Passed |

After the follow-up fixes, 490 Python tests passed and one was skipped. Ruff passed. The last web tests and production build passed after the final frontend change.

The opt-in prompt-injection classifier test requires its separately downloaded model. All sample comparisons use
read-only SQLite. No SQL Server or Power BI Service connection was used.


## Frozen evaluation setup

The evaluation asks the 30 prompts three times. Each request starts a new conversation, uses local
`qwen3.5:9b` with thinking off and requests eight sources. Enterprise AI receives the case's system scope.

The full ingest produced 2,379 passages, 4,438 graph nodes and 8,496 edges with `BAAI/bge-small-en-v1.5`.
The local collection held 195 old vectors after ingestion. The evaluation used a clean collection populated
from the completed ingest with one current vector per passage.

### Frozen results

| Run | Full / Partial / Fail | Cedarline only, full answers out of 12 |
|---|---:|---:|
| 1 | 28 / 1 / 1 | 12 |
| 2 | 28 / 1 / 1 | 12 |
| 3 | 28 / 1 / 1 | 12 |

All 90 responses completed. AI reviewer B wrote and graded the questions.
A local `qwen3.5:9b` pass proposed initial grades. AI reviewer B checked the responses and adjusted
grades when the model missed material facts or accepted unsupported claims. A full answer requires all
requested material facts, and a partial answer gives at least one useful fact while missing a required
result or giving an unsupported explanation. Enterprise AI recomputed both sides of each reconciliation
on the available data.

Enterprise AI's three runs gave the same grades. The partial answer listed the correct PetClinic
dependencies but omitted how the proposed DDL was handled (`SP19`). The failed answer sent a
CommerceOps reconciliation request to general model review (`SP29`). Later fixes made the first
reply say that the DDL was inspected as text and routed the second request to reconciliation. The
follow-up showed 32,000 cents from DAX on SQLite and 32,000 cents from the registered SQL, with the
embedded snapshot marked unavailable. Those follow-ups are separate from the frozen scores.

### Fixes after an independent review

AI reviewer A reviewed this work on 2026-11-18 with new questions that are not in the frozen set and found three
gaps. They are fixed, with tests. The frozen runs were not repeated, so the scores above are unchanged.

| Gap found with a new question | Cause | Fix |
|---|---|---|
| "Is this right for the number of resolved tickets?" with a `COUNT(*)` over all tickets returned "no issue" (106, not 97) | The review applied only a measure's `CALCULATE` filters, and only for columns named `…status`, `planned` or `resolved`, with `=` | It compares the query's aggregate with the measure's (`SUM(resolved)` is not `COUNT(*)`), applies any filter operator (`specialty_count > 0`), and adds a 0/1 flag the question names (`resolved`, "unplanned") when no measure is named |
| "Check which SQL views the Cedarline Power BI model imports" returned a full model review | Any question with "check" or "review" and "model" started the review | Only an explicit request starts it: "model review", "review/check the … model", "review relationships", "unused measures", "problems with the … model" |
| Dropping `bi.v_tickets.met_target` listed five unrelated ticket measures as possible dependents | The graph reaches dictionary entries through the view they document | Dictionary entries are kept only for a dependent measure or relation |

Checked against the data: the resolved-ticket query is corrected to 97, the unplanned-outage query to 2, and
the Specialists query to 4. The seven frozen SQL-review cases give the same corrections as before. The six
frozen model-review questions still start the review. The frozen impact cases keep their measures and pages.

