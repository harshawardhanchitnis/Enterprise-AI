# Merged-source integration and answer evaluation

**Historical checkpoint:** this records the first merged-source assessment. Subsequent fixes, warehouse
contracts and separately measured answer improvements are in [accuracy-improvements.md](accuracy-improvements.md).

15 November 2026. This checks the actual main checkout after Shopizer, the sales warehouse project and
selected WideWorldImporters warehouse rows were merged. It supplements the historical E1/E2/E4 results;
it does not replace them or extend their coverage retroactively.

**Finding:** local integration passes, but complete AI explanations and correct business SQL are not yet
reliable. With local Qwen 3.5 9B, **8 of 27 held-out answers** passed the frozen mechanical checklist
(nine unique questions, three repeats). Some failures reflect checker wording; others are genuine
wrong-table, wrong-join, tax-treatment and missing-source errors. Phase 5 remains open.

## Implemented fixes

- `src/eai/eval/sources_eval.py`: repaired the obsolete `answer_case` call so the new-source runner
  supplies the runtime. Reports now retain the answer, citations, findings and tool events. Model outages
  remain unscored, rather than being reported as answered cases. Agent checkpoints are isolated in memory.
- `src/eai/workspaces.py::estate_overview`: include Java endpoints, classes and interfaces. Previously
  Shopizer's Java-only system appeared empty in the estate overview despite having graph nodes.
- `src/eai/workspaces.py::schema`: show counts for explicitly restored warehouse tables using their
  schema-qualified metadata. Do not attach a transactional table's rows to an uncopied warehouse table
  with the same bare name.
- `src/eai/agents/toolbox.py::ToolOutcome.for_model`: compact large dependency/impact sets into valid
  JSON with citations, confidence labels and explicit omission counts. Previously raw truncation could
  hide most of the traversal. A dependency set is explicitly not an ordered call chain.
- `src/eai/agents/specialists.py::react`: on explicit multi-step tracing questions, reserve a tool slot
  for a source-backed dependency check if the analyst has only searched/read excerpts. It uses an ID
  returned by an actual tool, stays within the existing budget and permission/audit path, and records the
  automatic selection. It is disabled with the graph ablation. This does not guarantee the right starting
  object or a complete final explanation.
- Code/writer prompts ask for intermediate steps and exact method names. The planner now accurately
  describes partial warehouse row coverage instead of saying all warehouses have no rows.

Regression tests cover the runner's runtime argument and unavailable model, Java-only overview, qualified
warehouse row counts, graph-output citations/omissions, and a premature analyst stop within its budget.

## Application verification

The main index contains **1,307 passages, 3,222 nodes and 6,567 edges** across five systems. No ingestion
was needed for these display/agent fixes. The old 732/2,146/4,264 figures describe the earlier checkpoint.

| Check | Result | Evidence |
|---|---|---|
| Python suite | **349 passed, 1 skipped**, no errors/failures | `data/verification/new-sources/tests.xml` |
| Ruff | Pass | `ruff check src tests scripts/run_sources_evaluation.py scripts/serve_estate_verification.py` |
| Production frontend | TypeScript/Vite build passes | `npm run build` in `apps/web` |
| Existing CommerceOps UI | All seven assertions pass | `data/verification/browser-estate.json` |
| Merged-source UI | All five checks pass; no page errors | `data/verification/new-sources/browser.json` |
| Major-asset source evidence | All 483 overview assets and their overview edges resolve | `data/verification/new-sources/corpus.json` |
| New-source graph checks | **5/5 pass** | `eval/reports/sources/graph.json` |
| Phase 4 impact regression | **60/60 expected objects**, no false positives; 39/60 verified-only | `eval/reports/impact-latest.json` |

The new browser checks open Shopizer's order endpoint and repository trace, the sales warehouse master
and silver packages, the actual sales PBIX measure and its upstream CSV, and a free-form Shopizer chat
question with a cited inline diagram. They also verify the actual warehouse row counts and explicitly
empty WWI quality configuration. The existing seven checks cover grouping, filtering, missing arrivals,
execution timestamps, both affected reports, runbook source and the date-filtered CommerceOps metric.

These browser checks use the normal application and built frontend against the real merged index, with
no mocked responses. Authentication is disabled only in the loopback test configuration; state is kept
separate. Chat uses the extractive fallback there. LLM answer quality is evaluated separately below.

The warehouse schema now reports **Fact.Sale 228,265**, **Dimension.City 116,295** and **Dimension.Date
1,461** rows. Transactional Orders remains **73,595**. Independent reference SQL still gives Sinclair,
Wyoming as the first sales-by-city result, **564,498.70**, followed by the same four cities and totals.
These rows come from Microsoft's restored samples; CommerceOps remains a separate synthetic estate.

The two larger UI traces are not truncated: Shopizer reaches the repository (46 nodes, 4 possible links)
and Total Sales reaches the CSV (85 nodes, 31 possible links). Passing reachability is not proof that all
relationships are verified. The five CommerceOps checks still expose the four seeded input defects and
the passing warehouse-key check; both reports are listed as potentially affected.

## Development diagnosis, before held-out assessment

All these runs use local **Qwen 3.5 9B**, the merged corpus, and the C2 team. Only four source development
cases and one warehouse development case were used for changes. The checker/case files were not edited.

| Artifact directory under `eval/reports/sources/` | Source cases passed | Warehouse case | Interpretation |
|---|---|---|---|
| `merged-dev-baseline-20261115` | 1/4; mean fact coverage .782 | 1/1 | Reproduced incomplete code/metric answers |
| `merged-dev-improved-20261115` | Aborted | Not completed | Early output format was withdrawn; not used as a score |
| `merged-dev-improved-v2-20261115` | 1/4; .572 | 1/1 | Broader prompting made answers worse; that broader planning guidance was removed |
| `merged-dev-trace-check-20261115` | 2/4; .837 | 1/1 | Bounded source-trace check; some incompleteness remains |

The final development answers still miss parts of the full Shopizer service/repository path and the
Total Sales silver-load path. These paths exist in the graph; the agent does not reliably select and
explain all of them. The development difference is a single small run, not a reliable accuracy gain or
a comparison with earlier results served by a different hosted-model setup. The five-city warehouse answer passes and
its numeric values are grounded in an executed read-only SQL result.

## Separate held-out assessment

The final assessment **completed** in `eval/reports/sources/merged-heldout-20261115`: all six source and
three warehouse held-out cases, repeated three times. All 27 received model answers; none was excluded
as a model outage. No implementation changes were made in response to these results.

| Repeat | Source answers passing | Warehouse answers passing | Total |
|---|---|---|---|
| 1 | 2/6 | 2/3 | 4/9 |
| 2 | 1/6 | 1/3 | 2/9 |
| 3 | 2/6 | 0/3 | 2/9 |
| **All** | **5/18** | **3/9** | **8/27** |

These are repeated answers to **nine distinct questions**, not 27 independent questions or a general
accuracy estimate. `summary.json` says `complete` because every case ran and frozen hashes match; it
does not say that answer quality passed a gate.

| Case | Checklist passes | Observed limitation |
|---|---|---|
| S03: order-status endpoint and methods | 0/3 | Controller named; downstream history-recording path omitted |
| S04: customer-orders table/column/query | 1/3 | Other two omit the physical `CUSTOMER_ID` column |
| S05: absent Shopizer SQL DDL | 3/3 | Correctly recognises missing source evidence |
| D03: country lineage and cleaning | 0/3 | CSV and US/USA/DE normalisation omitted; SQL does contain that mapping |
| D04: Total Cost and source file | 0/3 | Describes some arithmetic; misses source `prd_cost`/`prd_info.csv` and sometimes exact DAX operator |
| D05: actual job schedule | 1/3 | All three recognise an unconfigured/example schedule; two fail the fixed refusal phrasing |
| W-H1: 2015 sales excluding tax and line count | 2/3 | Uses OLTP invoice tables; third answer includes tax in an amount labelled excluding tax |
| W-H2: top profit state | 1/3 | Two answers join warehouse city keys to unrelated transactional IDs |
| W-H3: warehouse fact coverage | 0/3 | All three count `Invoices` instead of `Fact_Sale` |

Answer times averaged 35.3 seconds, with a maximum of 166.2 seconds on this machine. This is observed
evaluation latency, not a concurrency or production performance benchmark. Raw reports retain the SQL,
tool errors, evidence, analyst findings and final answers for diagnosis.

Configuration: local `qwen3.5:9b`, model digest
`56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90`, 8,192-token context assumed (the server
gave 4,096, Ollama's default on an 8 GB GPU, as found on 16 November);
BGE-small embeddings, Jina reranking and hybrid retrieval. The application budget is four calls per
specialist and 40 per run. The historical local golden experiment imposed four shared calls per case;
this new-source run therefore is not a like-for-like score comparison with that experiment. Although
the configuration snapshot retains the configured hosted-model list, the Ollama provider bypasses it;
the runner rejects any answer served by another model.

`scripts/run_sources_evaluation.py` claims a new output directory, pins one local model and records its
digest, code/prompt/case hashes, corpus manifest, graph/passages/sandbox hashes, retrieval and safety
configuration, and budgets. It checks code/case and historical result hashes during the run. Each run
uses separate control state and memory checkpoints. `--final` is required for the whole held-out split;
selecting individual held-out cases is rejected.

The final runner summary confirms frozen inputs and historical results unchanged. An independent
post-run hash comparison also confirms unchanged graph, passages and all three sandbox databases:
`data/verification/new-sources/evaluation-integrity.json`. The snapshot records HEAD `3fac814` plus the
actual hashes of the uncommitted implementation under test; the commit ID alone is not its full version.
Derived per-case counts are in `data/verification/new-sources/evaluation-summary.json`.

Interpretation limits: the existing checker tests specified fact strings, expected numbers, citation
paths and refusal phrases. It is neither a human correctness rating nor a calibrated judge, and its
numeric-grounding field is not a general measure of factual grounding. AI reviewer A wrote the
source cases and implemented their integration. The model verifier's approval is not independent
proof of correctness.

Independent SQL checks in `data/verification/new-sources/warehouse-reference.json` verify the warehouse
coverage, 2015 sales/line count and top profit state. In the first held-out repeat, W-H3 queried
transactional `Invoices` and then described its **70,510** rows as the sales fact-table count, instead of
the actual **228,265** `Fact_Sale` rows; the verifier still approved it. W-H1 passed the numeric checker
using transactional invoice lines whose totals happen to match the requested warehouse aggregate.
That numeric pass does not establish correct warehouse table selection. In repeat 3, W-H1 summed
tax-inclusive `ExtendedPrice` and labelled **62,090,220.81** as excluding tax, rather than the correct
**53,991,490.45**. D05 correctly said the job's
exact schedule was not established, but failed the checker's fixed refusal phrases. These distinctions
are retained rather than changing the frozen checker or upgrading pass counts manually.

In repeat 2, W-H2 joined the warehouse's surrogate `City Key` to transactional `Cities.CityID`, then
reported Massachusetts with profit 104,149.80. The correct warehouse join uses `Dimension_City` and gives
Texas, 5,965,592.00. Both SQL statements execute, but only the latter preserves the intended key meaning.
Read-only execution and matching a result to a citation do not validate that join's business meaning.

## What remains

1. Strengthen table selection and join validation: distinguish OLTP from warehouse facts, expose the
   qualified-to-physical table mapping in catalog context, and use approved dimensional joins/metrics.
   A successful SELECT must not be enough to approve the answer's meaning. Improve complete code/ETL
   explanations with explicit ambiguity and missing-stage detection. After inspecting these held-out
   results, use fresh development questions and a new independent test set to measure further tuning.
   Preserve all current run artifacts.
2. Add approved WWI warehouse business-metric definitions and quality rules. Queryable rows and schema
   counts work, but the new warehouse has no configured curated metric or quality pack. The UI correctly
   reports that no checks are configured.
3. Done since: Phase 5 judge calibration (labels by AI reviewer A) and E3. E1/E2/E4 remain historical completed experiments;
   the new C2-only source assessment is not a rerun of their comparisons/security fixtures.
4. Rebuild the deployment Docker API image before demonstrating this checkout through Compose. The
   frontend build and local application tests do not update an existing image.
5. Resolve sales-warehouse CSV attribution/provenance before a submission that includes those files or
   rows. No new source licence is inferred here.
6. Complete the previously documented customer SQL Server, actual SSIS runtime, Power BI Service and
   Power BI Desktop refresh checks in the corresponding environments. Local SQL Server/Agent validation
   already exists; this work does not establish those external integrations.

Phase 5 is **not complete**. This validation establishes local integration and records answer-quality
limits; it does not certify production readiness.

## Reproduction

Build the frontend and run the suite/linter normally. For browser checks, stop any process holding
embedded Qdrant, then start the helper in one terminal:

```powershell
python scripts/serve_estate_verification.py --all-sources
# A second terminal with playwright-core resolvable from apps/web:
node scripts/verify_new_sources_browser.cjs
node scripts/verify_estate_browser.cjs
```

Stop the helper before evaluation. With Ollama serving the local `qwen3.5:9b` model on port 11434:

```powershell
python scripts/run_sources_evaluation.py --out eval/reports/sources/another-dev-run --split dev
# Only after freezing changes, with a fresh output directory and untouched held-out questions:
python scripts/run_sources_evaluation.py --out eval/reports/sources/another-final-run --split heldout --final --repeats 3
```

The actual run artifacts live in ignored `data/` and `eval/reports/` directories. Preserve/copy them when
archiving the submission; committing this document alone does not include those files.
