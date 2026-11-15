# Answer reliability and warehouse contracts

15 November 2026. This records the changes made after the merged-source audit. Earlier E1/E2/E4 and
the first new-source assessment remain historical results. None of their answer/case files was rewritten.

**Current finding:** the accuracy controls, metrics and quality rules are implemented and pass their
checks. Near-perfect accuracy across arbitrary questions is **not established**. The full model runs
below measure the pre-hardening v2 snapshot; the final hardening changes have separate acceptance
evidence and have not been assigned a new held-out model score.

Use **Data** for the verified query/metric path and **Agent team** for the measured tool-based code/BI
explanations. **Ask** remains the fixed retrieval baseline; these C2 scores do not measure that tab.

## What changed

The system now retains the original question when executing a data step. A shortened planner goal
cannot silently remove the warehouse identity, requested period or business meaning. Schema linking
uses restored-table metadata and source-declared foreign keys, including the physical names of copied
warehouse facts and dimensions. It exposes logical-to-physical names and the correct date/key roles.

`query_semantics.py` checks generated SQL before execution. Explicit warehouse questions cannot be
answered with transactional invoice counts. Warehouse joins must connect through declared key
predicates; guessing a surrogate-to-transactional ID join is rejected. Known tax-inclusive amounts
cannot simply be relabelled as excluding-tax revenue. Denials pass through the normal tool audit and
repair flow; data-role and read-only controls remain in force. The same checks apply to direct data
answers and agent queries, including queries where the model omitted an explicit system.

These checks are conservative. They are not a proof of arbitrary SQL's business meaning. Derived-table
warehouse joins whose key lineage is unresolved are refused; intentional cross-database reconciliation
requires a separately approved mapping. Opaque monetary names and every possible natural-language
negation are not understood automatically.

Source explanations now have a read-only `inspect_asset` tool with actual dependency paths, source
windows, JPA declarations and related query implementations. Exact, unique names in the question take
precedence over related search hits; chart/report questions can resolve a uniquely named BI field.
The packet preserves business calls before helpers and shares its space across the path. Long SQL
procedures are excerpted around the relevant lineage fields instead of only their opening lines.
Possible relationships and omitted coverage stay explicit. Source-only scopes no longer offer database
tools to an analyst when no database exists there.

The final answer retains actual requested DAX definitions and source-function attribution. For query or
cleaning questions it can display relevant retrieved source code alongside the paraphrase. These are
read from already obtained indexed evidence, not stored answers or evaluation facts. Final query-citing
claims also receive a numeric check, so the answer writer cannot introduce a number absent from the
cited query result. Source-only numbers and graph counts have their own evidence and are checked
separately.

The SQL connector now handles a single CREATE wrapped in sqlglot's `Block(Create, Semicolon)` after a
trailing comment. This restores product-view output columns and the missing cost lineage. The graph/
sandbox consistency check resolves physical warehouse names using metadata rather than reporting a
false missing-table contradiction.

## Warehouse capabilities added

Team-authored definitions live in `demo-estate/wwi-operations/warehouse.operations.json` and
`warehouse-contract.md`; their source is configured as `wwi-operations` in `config/settings.yaml`.

Four metrics execute without an LLM and appear in the existing Data UI:

| Metric | Meaning |
|---|---|
| `warehouse_sales_totals` | Excluding-tax sales, tax, including-tax sales, stored profit and sale-line count |
| `warehouse_profit_by_state` | Profit grouped through the declared warehouse City Key |
| `warehouse_sales_by_city` | Top 100 city/state groups by excluding-tax sales; equal city names in different states remain distinct |
| `warehouse_sales_coverage` | Actual fact-row count and invoice-date endpoints |

All support inclusive API date filters on Invoice Date Key. Sale lines are explicitly different from
invoices. Monetary results retain source units; no currency conversion or unsupported currency label is
inferred. This is a historical sample, with no invented live refresh or job history.

Eight quality rules check nonempty fact rows; unique/present sale, city and date keys; sale-to-city and
invoice-date foreign keys; non-NULL monetary amounts; and tax reconciliation to one cent. All pass on
the actual restored warehouse. Independent synthetic tests corrupt keys, tax totals and money values
and confirm the appropriate rules fail. Runbooks/glossary explain the grain, key identity, date role,
tax meaning, coverage and investigation steps.

## Verification

The rebuilt index has **1,325 passages, 3,252 nodes and 6,641 edges**. The warehouse rows are unchanged.
The local browser checks exercise the actual merged index and standard built frontend. They verify
all eight warehouse checks and the dated 2015 metric, including **53,991,490.45** excluding tax and
**71,898** sale lines. The existing CommerceOps checks still pass.

Artifacts are under `data/verification/accuracy/`, with current browser results in
`data/verification/new-sources/browser.json` and `data/verification/browser-estate.json`.

The final Python suite has **387 passed, one optional classifier test skipped**, with no failures.
Ruff passes. The merged-source browser suite passes seven checks and CommerceOps passes seven. Detailed
quality and metric results are saved in `warehouse-quality.json` and `warehouse-metrics.json` beside
the test XML. Versioned metrics run with zero model calls.

The five source graph traces pass. The frozen Phase 4 impact set still finds all **60/60** expected
objects, but reports **12 extra possible operational consumers** for its warehouse tax-column case.
All twelve come from the new `wwi-operations` source and its declared table-level associations; the
old fixture has no labels for these metrics, checks or notes. Do not report this as zero false positives
on the expanded inventory. Some associations are broad: refine column-specific operational dependency
contracts and author a separately reviewed expanded impact set before claiming precise full-estate
schema-break accuracy. The original-scope expected objects remain present.

## Evaluation protocol and results

The previous source assessment scored 8/27 repeated answers with local Qwen 3.5 9B. Those nine questions
have now been inspected, so subsequent runs on them are **seen regressions**, not new held-out evidence.
Development attempts and the stopped regression are retained in `eval/reports/sources/accuracy-v2-*`.
No score is claimed for an aborted partial run.

A separate set in `eval/sources/accuracy_v2.jsonl` contains six development and ten held-out questions.
Numerical references were calculated independently with read-only SQLite queries; code/DAX facts came
from pinned source files and the actual PBIX definitions. The set was frozen before its first live evaluation
(SHA-256 `3e9a3597e3da8cb14f3d147f856e1f54810d43478be4046b25391fc767a92c12`). All six development cases
passed their first run. No implementation was tuned on held-out output while the v2 run was active.

The v2 runs completed with recorded code/prompt/catalogue/case hashes, the new corpus and actual sandbox
hashes, and separate control state. Code and historical artifacts stayed unchanged during each run.

| Assessment | Scope | Checklist passes | Verifier approvals | Passed both |
|---|---|---|---|---|
| Seen regression, local Qwen 3.5 9B | Nine previously inspected questions, one repeat | 8/9 | 9/9 | 8/9 |
| Fresh local Qwen 3.5 9B | Ten distinct questions, three repeats | 27/30 | 28/30 | 25/30 |
| Existing configured primary | Five separate fresh questions, one repeat | 5/5 | 5/5 | 5/5 |

The local repeats each score 9/10. The dated state/province profit question is wrongly refused in two
repeats despite available data and declared joins. One enum answer omits the exact Java enum class
name. Two unanswerable-case answers have invented citation handles even though the refusal checker
accepts them; the verifier rejects those drafts. Therefore **27/30 is a checklist result, not proof of
90% fully supported correctness**. The model verifier can also approve an incomplete or incorrect
availability explanation. The seen regression's remaining miss is the intermediate `prd_cost` name.

The separate primary assessment uses the already configured
`nvidia/nemotron-3-ultra-550b-a55b:free`, with its normal 16,000-token configuration and no fallback model.
It checks different questions: May 2014 sales/tax/line count, 2013 top-three profit states, Java
DATE_PURCHASED mapping, Total Orders distinct-count meaning, and unavailable live production job
history. All five are answered with valid citations; all recorded serving-model IDs match the pinned
primary. This is a small smoke assessment, not a like-for-like model ranking or global accuracy estimate.

Artifacts:

- `eval/reports/sources/accuracy-v2-release-seen/`
- `eval/reports/sources/accuracy-v2-release-heldout/`
- `eval/reports/sources/accuracy-v2-configured-primary/`

Local answer times average 33.0 seconds, maximum 184.3; primary times average 107.7 seconds, maximum
290.3. These are single-user observations, not load tests or a production latency guarantee. The longer
source investigations still need performance work.

The release allows two writer/verifier correction rounds instead of one. Source code blocks are now
checked as attributed blocks, rather than treating every reproduced source line as an uncited prose
claim. An unattributed block still reduces citation coverage, and an unknown attribution is rejected.
This citation-format fix is covered by independent synthetic tests; the frozen answer checker and
reference cases were not changed.

## Final hardening after the full model runs

The completed v2 results motivated additional hardening. The v2 cases are now seen development evidence;
their recorded scores are preserved and must not be presented as a new held-out score for these changes.

1. **Supported profit-by-state questions bypass SQL generation.** An opt-in `MetricIntent` in the
   versioned definition recognises state/province profit requests with an optional calendar year and
   numeric top-N. The service runs the approved query with validated parameters, using actual current
   sample rows. It stores no question answers or totals. Unknown words, exclusions, average/lowest,
   extra numeric filters, multiple/fiscal years, boolean/year-ranking questions and oversized ranks
   fall back to the ordinary SQL path instead of losing a constraint. Other questions remain available.
2. **Source verification fails closed.** After correction rounds are exhausted, a failed draft is
   withheld from the final answer. The user gets an explicit inability to verify, not an unsupported
   paragraph with invented handles. The rejected draft remains in the run state for audit. Abstaining
   can reduce answer coverage; it is not counted as a correct answer to an answerable question.
3. **Exact intermediate field names stay in the answer.** Source-file/lineage questions for a measure
   include a compact table of upstream SQL fields already retrieved through tools, with their actual
   evidence handles and confidence labels. Measure names are resolved using canonical metadata,
   including the bracketed names stored by the real BI connector. The actual indexed Total Cost
   acceptance check now retains `prd_cost`, the source `SUMX` expression and valid citations. No source
   field is added unless its evidence has been obtained. Possible mappings remain explicitly uncertain.

Five additional actual-warehouse acceptance queries match independently written reference SQL with
**zero model calls**, covering 2014 highest province, 2015 top-two states, all-time highest state, all
2016 province totals and 2014 top-four states. Tests also reject unsupported filters and prove that an
invalid-citation draft cannot appear in the final answer. The browser repeats the formerly troublesome
2016 free-text query: **Texas, 651,489.40**, with zero model calls. Evidence:
`data/verification/accuracy/post-assessment-metric-acceptance.json` and
`data/verification/new-sources/warehouse-operations.png`.

The actual-graph source formatting check is recorded in
`data/verification/accuracy/post-assessment-lineage-acceptance.json`; its citation coverage is 0.8.
These are acceptance checks of the final deterministic paths, not a new held-out AI accuracy score.

The hardening metadata does not change indexed passages or graph facts; both versions of the catalogue
produce identical connector output, so another ingestion is unnecessary. The final code/contracts and
data hashes are in `data/verification/accuracy/post-hardening-final-snapshot.json`. The six changed
pre-hardening files are archived in `data/verification/accuracy/v2-source/` to preserve the measured
version. The two formatting files were reconstructed by reversing their exact additions and accepted
only after matching their original model-run SHA-256 hashes.

This is an assistant-authored source-based set, not an independent human evaluation. Exact-string and
number checks can both penalise valid wording and overlook semantic errors. Nine or ten questions
repeated three times are not dozens of independent questions, and a high result cannot establish
near-perfect accuracy for arbitrary repositories, models or enterprise SQL. The system's structured
source definitions and deterministic metrics are part of the product being evaluated.

## Remaining boundaries

Judge calibration (using AI-generated labels) and E3 are done; see the
[evaluation report](evaluation-report.md). A wider independently labelled evaluation remains open. Evaluate uncertainty,
unanswerable questions, ambiguous assets, unsupported SQL and incorrect-key traps as well as ordinary
questions. Preserve the fresh held-out results and use new cases for further tuning after examining them.
Default hosted-model quality is not inferred from local Qwen measurements.

Fresh independent questions must measure the hardened release before claiming near-perfect general
accuracy. Expand approved metric intents carefully; preserve unsupported filters and the distinction
between an unanswerable question, an unjustified model refusal, and a withheld unsupported draft. Check
the Ask baseline separately if it will be used in the capstone demonstration.

The four metrics and eight checks cover the selected restored warehouse tables, not every warehouse
dimension or every future business definition. Scheduled alerts, live customer connections, actual SSIS
execution, Power BI Service and Desktop refresh retain their previous integration boundaries. The Docker
API image is not updated by these source-code tests. CSV provenance requirements are unchanged.

The raw evidence in `data/` and `eval/reports/` is ignored by Git. Preserve those directories with the
submission evidence; the report and committed source alone do not contain the model-run artifacts.
