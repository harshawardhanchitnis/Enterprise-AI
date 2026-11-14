# Phase 4 gate record

The roadmap's Phase 4 (signature challenges and workspace) asks for:
- cross-layer impact (A) with its ground truth;
- verified data answers (B);
- the unified map explorer;
- audience workspaces.

Its gate: **A and B measured on development cases.** Both are measured below. The roadmap's rule
for this phase is to freeze the ground truth for both challenges before tuning either. That was done
in its own commit, `f483fc0`, before any change to the graph or the data answers.

## The frozen ground truth

| | A: cross-layer impact | B: verified data answers |
|---|---|---|
| File | `eval/impact/cases.jsonl` | `eval/data_answers/cases.jsonl` |
| Cases | 8 changes: 4 PetClinic, 4 WideWorldImporters | 18 questions: 13 WideWorldImporters, 3 PetClinic, 2 the data cannot answer |
| Written | by hand from the source files, not from the graph's output | by hand: the question, the SQL that answers it, and the result that SQL returns on the sample databases |
| SHA-256 (LF line endings) | `8b12774ca5280723…` | `91e43ed55494bf16…` |
| Scoring | `src/eai/eval/impact_eval.py`, frozen with the cases | `src/eai/eval/data_eval.py`, frozen with the cases |

**Both sets are development cases.** I tuned on them, so they cannot show how well the tuning
generalises. The held-out cases for Phase 5 must be written by someone who has not seen the tuning,
as the roadmap's team rules ask.

### How A's cases were written

Each case names one change (a column rename, a Java property rename, a procedure's result column) and
lists every object a reviewer would open, found by text search over the raw files and by reading each
hit:
- the PetClinic Java code, templates and SQL scripts;
- the team's analytics views and Power BI project;
- the WideWorldImporters OLTP and warehouse projects, its SSIS package and both `.pbix` reports.

Each object is on one of three levels:
- **must:** it breaks, or shows wrong results, unless it is changed too. A miss lowers recall.
- **may:** it is touched only through an alias that shields it, through a container, through a related
  object the change leaves alone, or by a separate application on the same model. It is neither
  rewarded nor penalised.
- **must not:** a near-miss that a name-based or table-level guess would report. Any reported object
  that is neither must nor may counts as a false positive.

The graph was used only to spell object IDs. Objects the graph had no node for (Thymeleaf templates, the
PetClinic data script) got IDs in the same style.

The eight cases hold 60 *must* objects across:

| Layer | Must objects |
|---|---|
| Code | 16 |
| Database | 25 |
| Power BI | 18 |
| ETL | 1 |

## A: cross-layer change impact

`eai impact-eval` runs the graph's impact walk from each changed object; no model is involved.
- **Precision** counts every reported object that is not a *may* object.
- **Verified-only** keeps the objects reached through parsed links, and drops those reached through a
  *possible* step.

| | Recall | Precision | Verified-only recall | Verified-only precision | False positives |
|---|---|---|---|---|---|
| **At the freeze** (`f483fc0`) | 0.683 (41/60) | 0.25 | 0.417 | 0.49 | 123 |
| **Now** (14 November 2026) | **1.0 (60/60)** | **1.0** | 0.65 | 1.0 | 0 |

Recall by layer now: code 16/16, database 25/25, Power BI 18/18, ETL 1/1.

**How it got there.** Each step is a general rule for the graph, not a patch for a case. The table
shows the measure after each one:

| Step | What changed | Recall | Precision |
|---|---|---|---|
| 0 | At the freeze | 0.683 | 0.25 |
| 1 | `impact()` answers "what may break". Rows that change downstream (data lineage) are listed only on request: a rename or a dropped column changes no rows. The CLI, the API and the agents' tool still show lineage, labelled. | 0.65 | 0.453 |
| 2 | Column lineage through Power BI native SQL queries: each output column maps to the source columns it is computed from, and the query depends on its join and filter columns | 0.75 | 0.489 |
| 3 | Scanned T-SQL records the names its code uses and where it takes whole rows (`SELECT *`, `INSERT` without a column list). Code that reads a table but never names a column is not affected by that column. References inside dynamic SQL strings are kept, marked possible. `ALTER TABLE` counts. | 0.783 | 0.573 |
| 4 | When a change reaches a SQL procedure or function through what its body reads or writes, its callers are not affected: its interface stays the same. | 0.783 | 0.723 |
| 5 | A system-versioned table's history table changes with it. PostgreSQL's default `public.` schema in Power Query resolves. An entity's inherited `@MappedSuperclass` fields count as its mapped columns, so it is not a table-level guess. | 0.817 | 0.831 |
| 6 | The walk remembers which entity's mapping it entered through an inherited field. Calls on an unrelated sibling class are not followed: `pet.getName()` when `types.name` changed. | 0.817 | 1.0 |
| 7 | New sources: Thymeleaf templates (which properties each page shows or binds) and the PetClinic data script (which columns it writes). Spring Data derived queries (`findByLastNameStartingWith` depends on `lastName`). | 0.983 | 0.983 |
| 8 | A template's property on an inherited field gets the same sibling check as a call | 0.983 | 1.0 |
| 9 | A `@ResponseBody` endpoint depends on the getters of the type it returns, and of the project types those getters return, two levels deep: Spring writes them as JSON fields (added 14 November 2026, after the first gate record) | 1.0 | 1.0 |

**Changed after the freeze, said plainly:**
- **Resource file IDs.** Java resource files now get IDs from their classpath path
  (`data:script:db/postgres/data.sql`, `code:template:templates/owners/ownerDetails.html`). That is how
  Spring names them, and it is how the frozen cases name them. Before, a script's ID was
  `data:script:<source>/<path>`. The convention was set to match the cases, which were written first.
- **One expectation in an older test.** An ETL test expected the SSIS task that runs a load procedure
  to be affected by a change to the table the procedure writes. Under rule 4 it is not; the test now
  says so.

**The last miss, now found:** `GET /vets` returns `Vet` objects as JSON, so renaming the `lastName`
property renames a JSON field. Rule 9 models what a `@ResponseBody` endpoint sends.

**Limits:**
- **Tuned on these cases.** Eight development cases, written and tuned on by the same person. A
  precision of 1.0 is unlikely to hold on held-out cases. The rules are general, but they were chosen
  by looking at what these cases got wrong.
- **Many results are only possible.** 21 of the 59 found objects are reached through at least one
  possible step (verified-only recall is 0.633), mostly table-level links read by a token scan and
  template properties typed by Spring's naming convention.
- **Not measured yet:** the team's answers to these questions (`eai impact-eval --answers`). OpenRouter's
  free daily requests were used up. That is Phase 5's E4 comparison (graph-verified impact against
  impact the model infers).

## B: verified data answers

The service (`src/eai/data_answers.py`, `POST /api/data/ask`, the Data tab) works in five steps:
1. **Schema linking (code):** it picks the tables whose names or columns the question mentions, the join
   keys the database declares (foreign keys, from the graph) and a sample row of each.
2. **The query (free model):** the model writes one SELECT, or says the data is not there.
3. **The run (sandbox):** the sandbox checks it (SELECT only, known tables, row cap, time limit) and runs
   it. A refused or failed query goes back to the model with the error, at most twice.
4. **The answer (free model):** the model writes the answer from the result, citing it as [Q1].
5. **The trace (code):** code looks for every number in the answer in the result. An answer with an
   untraced number goes back once, then is shown as **not verified**, with the numbers named.

`eai data-eval` scores each answer on four things:
- **Result match:** the run's result equals the hand-written query's (same rows; every gold column found
  in the result).
- **Answer hit:** the answer states the expected values.
- **Traced:** the share of the answer's numbers found in the run's results.
- **Refused:** whether the two unanswerable questions were refused.

**Re-measured on 14 November 2026, after the Phase 4 fixes.** Both runners ran on the same Gemini free
chain (`EAI_LLM_CHAIN=gemini:gemini-3.6-flash,gemini:gemini-3.5-flash-lite`). The team's Data & BI Analyst
now answers data steps with the verified service, its queries still passing through the team's tool hooks:

| Runner | Result match | Answer hit | Refused | Traced (mean) | Answers with untraced numbers | Model calls | Time |
|---|---|---|---|---|---|---|---|
| **Agent team (C2), with the verified data step** | **14/16** (10/16 before) | **16/16** (14/16) | **2/2** (1/2) | 0.933 (0.831) | 2 (4) | **90** (141) | 430 s (703 s) |
| **Verified data-answer service** | 14/16 | 16/16 | 2/2 | 0.933 | 2 | 34 | 469 s |

Model calls by provider, today:
- **The team:** all 90 calls on Gemini 3.5 Flash-Lite.
- **The service:** Gemini 3.6 Flash answered 12 cases and 3.5 Flash-Lite 7.

Gemini reports no cost, so these calls are counted as calls without cost information, as before. The
OpenRouter key was not used (0 of its 50 free daily requests).

**What changed for the team:**
- **Fixed:** B03 and B06 (yesterday no query ran), B05 and B07 (yesterday the last query was a check),
  B14 (yesterday the name came back as two columns), and B18 (yesterday's refusal wording was not
  recognised).
- **Regressed:** B15. Yesterday's query read the specialty count from the view; today's returns the name
  only, so the result match fails although the answer names the right vet.

**The four cases both runners miss today:**
- **B05:** right labels and counts. The frozen scorer reads the month digits in "2016-01" as numbers.
- **B06:** right answer. The scorer reads the "48" in the product name as a number.
- **B08:** right counts. The no-group row is labelled "None", or left empty, instead of "(none)".
- **B15:** the right vet, without the count column.

None is a wrong number. The service's own check accepts B05 and B06.

**The first measurement, 13 November 2026** (before the fixes), is kept below.

Measured on 13 November 2026, on all 18 cases. The two runners first used different free models (the
pinned OpenRouter model's 50 free daily requests ran out partway through the day), so the service was
also run on the team's model, Gemini's free tier, for a like-for-like comparison:

| Runner | Model (free) | Result match | Answer hit | Refused | Traced (mean) | Answers with untraced numbers | Model calls | Time |
|---|---|---|---|---|---|---|---|---|
| Agent team (C2), the baseline | Gemini 3.5 Flash-Lite (17 cases), 3.6 Flash (5) | 10/16 | 14/16 | 1/2 (2/2 read by hand) | 0.831 | 4 | 141 (7.8 a question) | 703 s |
| **Verified data-answer service** | Gemini 3.5 Flash-Lite (18), 3.6 Flash (1) | **14/16** | **16/16** | **2/2** | 0.933 | 2 | **34** (1.9 a question) | **197 s** |
| **Verified data-answer service** | `nvidia/nemotron-3-ultra-550b-a55b:free` (all) | **15/16** | **16/16** | **2/2** | 0.969 | 1 | 38 (2.1 a question) | 374 s |

**On the same model, the service beats the team on every measure:**
- **Results:** 4 more match the hand-written queries.
- **Answers:** both of the team's wrong answers come right.
- **Model calls:** a quarter as many.
- **Time:** under a third.

**The team's misses:**
- **B03 and B06:** the team never ran the query that answers the question. It reported table sizes
  instead, and B03's answer says the list is missing.
- **B05 and B07:** the last query was a check (the date range, a row count), not the answer.
- **B08 and B14:** right numbers, in a different shape.

**How to read the scores:**
- **A strict result match.** A miss also counts a different label or shape for the right numbers:
  - B08 labels customers without a buying group "None" or "No Buying Group" where the hand-written query
    says "(none)".
  - B15 returns the vet's first and last name as two columns.
  - The team's B14 does the same with the owner's name.
- **One refusal the team made but the scorer missed.** The team's B18 answer says no column stores a visit
  cost, but in words the frozen scorer's refusal check does not list. It is counted as not refused; read
  by hand, the team refused both.
- **Two kinds of false "untraced" numbers:**
  - The frozen scorer reads digits inside names as numbers: the "48" in "despatch tape 48mmx75m", and
    the month in "2016-01".
  - The team's row counts from `describe_table` are untraced only because the scorer reruns `run_select`
    queries alone.

**The verified service's run on the pinned model:**
- **Model:** every call was served by the pinned free model `nvidia/nemotron-3-ultra-550b-a55b:free`.
- **Speed:** a median of 17 seconds a question (374 seconds for all 18).
- **Cost:** every call reported a cost of exactly 0; the model client stops a run at any other amount.
  The OpenRouter key's usage stayed at 0 credits. A count of cost flags in the report's
  `reported_cost_total` was summed as if it were money (38); the runner now sums the amounts.

**Gemini's cost.** Gemini reports no cost, so its 175 calls (141 for the team, 34 for the service) are
counted as calls without cost information, not assumed free. The key's project has no billing account,
as its owner confirmed (`GEMINI_FREE_TIER_CONFIRMED`).

**What the service missed on the pinned model:**
- **B08** has the right counts (261, 201, 201). The query labels customers without a buying group "No
  Buying Group" where the hand-written query says "(none)", so the strict result match fails it.
- **B06** is correct, but its answer counts as untraced: the "48" in the product name "Black and orange
  fragile despatch tape 48mmx75m" reads as a number. The service's own check marked the answer not
  verified for the same reason. After the run, the service learned to accept digits inside the result's
  text values. The frozen scorer is unchanged.

**Two fixes after the first batch.** The first batch (B01 to B06) found two problems, and both were fixed
before the full run (that batch is kept as `eval/reports/data-verified-1-before-fixes.json`):
- **B05:** months came back as `01`…`05`. The query prompt now says to label a month as `YYYY-MM`.
- **B06:** the free model twice returned an empty answer. The service now asks again, then writes the
  answer from the result by code.

**Limits:**
- **Tuned on these cases.** 18 development cases, written by the builder, who also tuned the service on
  them (the two fixes above).
- **Held-out cases still to come.** Questions written by someone else are Phase 5's.
- **Strict result match.** It compares the last query only: a correct number in another shape counts as a
  miss.
- **One run of each.**

**Reproduce:**
- `eai data-eval --runner verified` (or `--runner team`).
- `scripts/run_data_eval_batches.ps1` runs the cases in three batches, so an interrupted run keeps what
  it finished.
- `python scripts/merge_data_eval.py` merges the batches.

## The data the answers run on

The sample databases are the two systems' SQLite copies.

**PetClinic:**
- Built from the repository's scripts.
- 10 owners, 13 pets, 4 visits.

**WideWorldImporters (OLTP):**
- **Source:** restored from Microsoft's backup `WideWorldImporters-Full.bak` (127 MB, release
  wide-world-importers-v1.0, SHA-256 `e842bad6…`).
- **How:** `eai sandbox build --system wideworldimporters` restores it in a throwaway SQL Server 2022
  Developer container (image pinned by digest), copies the tables, then removes the container. It took
  44 seconds.
- **Licence:** the owner accepted Microsoft's SQL Server 2022 Developer licence terms for this
  development use.
- **Contents:** 31 tables, 1,057,452 rows (for example 73,595 orders, 231,412 order lines, 663
  customers), each count checked against SQL Server's.
- **Left out on purpose:** history tables and views, recorded in `data/sandbox/wideworldimporters.json`
  so the agents' graph-versus-database check does not report them. Binary columns (photos, password
  hashes) are kept but left empty.
- **Not copied:** the warehouse (WideWorldImportersDW). A question about it still makes the agent team
  replan to the graph (agent case a05).

## The map explorer and the workspaces

**The Map tab** replaces the impact list:
- **Three views:** "what breaks if it changes", "what it depends on" and "neighbours" (one to three hops).
- **The diagram:** objects in lanes by layer (code, API spec, database, ETL, Power BI, docs), with layer
  filters.
- **Data lineage:** an optional toggle.

Every box and arrow comes from the graph; possible links are dashed.

**The Workspaces tab** has one entry point per audience from the roadmap:

| Audience | What it shows | API |
|---|---|---|
| Software developers | the map from a controller method, with example questions | `/api/graph/neighbourhood`, `/api/graph/dependencies` |
| Java developers | the Spring map: each endpoint's handler, the repositories it reaches, their entities and tables | `/api/workspace/spring-map` |
| AI developers | this assistant's prompts, free model chain, agents and the tools each may call, MCP servers | `/api/workspace/ai-inventory` |
| Product developers | the REST API from its OpenAPI spec, the schemas each operation uses, and matching code endpoints | `/api/workspace/api-map` |
| Data engineers and DBAs | a schema explorer (rows in the sample, readers, impact and lineage links), and verified data answers | `/api/workspace/schema`, `/api/data/ask` |
| BI developers | Power BI models: tables and their sources, measures with their DAX, visuals and their fields, and verified data answers | `/api/workspace/bi-models` |

Checked in the browser against a local API on 12 November 2026. Every workspace loaded its data, and
the map drew the 15 objects that renaming `owners.telephone` affects. A live data question then failed
cleanly: every free model in the chain was rate-limited, and the page showed "no answer" with the reason.
