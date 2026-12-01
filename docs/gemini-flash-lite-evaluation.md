# Gemini 3.5 Flash-Lite accuracy on 32 new questions

**Result on 21 November 2026.** The frozen checker passed **28 of 32 answers (87.5%)**. A separate reading of the returned answers and their cited excerpts found **30 of 32 answers (93.75%)** substantively correct and supported. The checker result remains the primary score. This is one run of the fixed, citation-backed answer workflow (`c0`).

## Scope and controls

- Four source-derived questions per system. The set covers code, API routes, data values, BI, ETL and two unanswerable questions. The three sample row or aggregate answers were checked by independent read-only SQLite queries before the run.
- The question set and reference answers were frozen in commit `b9ce516` before inference. The normalized question strings were checked against 259 existing JSONL prompts in the evaluation tree. New wording and questions can still involve previously indexed source objects.
- The configured chain was exactly `gemini:gemini-3.5-flash-lite`. All 32 records identify `gemini-3.5-flash-lite`, with one completed generation call per answer. The run used the existing free-tier confirmation interlock. The provider response contained no cost field. No model judge, paid route or fallback model was used.
- The run used the existing local index and recorded build `b9ce516+changes` because the checkout had local working files. This exercise measures the fixed retrieval and generation workflow. It does not benchmark multi-agent tool execution, the live deployment, or every supported answer mode.

## Results by system

| System | Frozen checker | Evidence review |
|---|---:|---:|
| Cedarline | 3/4 | 3/4 |
| CommerceOps | 4/4 | 4/4 |
| PetClinic | 4/4 | 3/4 |
| WideWorldImporters | 3/4 | 4/4 |
| Shopizer | 4/4 | 4/4 |
| Sales Warehouse | 4/4 | 4/4 |
| dbt Codegen | 3/4 | 4/4 |
| WideWorldImporters wiki | 3/4 | 4/4 |
| **Total** | **28/32 (87.5%)** | **30/32 (93.75%)** |

Median full-answer latency was **2.6 s**, and nearest-rank p95 was **4.4 s**. All 32 cases produced an answer eligible for scoring. No case-level errors were recorded. The case logs do not provide an exhaustive count of internal provider retries.

## Where the checker and evidence review differed

| Case | Frozen checker | Evidence review |
|---|---|---|
| GF03 | Failed the expected-file list. | The sample README explicitly supports counting the same subscriber in multiple incidents. |
| GF04 | Passed on `85` and the prescribed citation. | The answer then cast doubt on that same 85-row snapshot total. Read-only SQLite confirmed 85. |
| GF10 | Passed on route-related text and an expected citation. | It gave the MVC `/visits/new` route, but omitted the REST collection path documented in the OpenAPI specification. |
| GF13 | Failed on the exact `city key` phrase. | The response stated that an unresolved city lookup gets key `0` and cited the load procedure. |
| GF26 | Failed the expected-file list. | The cited dbt test's expected YAML explicitly lists the two correct column names. |
| GF32 | Failed the refusal phrase check. | It correctly explained that the project has no observed ETL run history and gave no invented timestamp. |

This score cannot establish a gain over Qwen or a previous model score because those runs used different questions or answer configurations. The [frozen questions and answers](../eval/golden/gemini-flash-lite-new.jsonl) are reproducible with `EAI_GOLDEN_CASES` set to that file, a fresh `EAI_GOLDEN_REPORTS` directory, `EAI_LLM_PROVIDER=free`, `EAI_LLM_CHAIN=gemini:gemini-3.5-flash-lite`, and `eai golden run --arm c0 --split heldout --final`.
