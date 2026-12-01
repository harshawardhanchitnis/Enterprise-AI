# Accuracy work after Phase 5

16–17 November 2026. The owner asked for the best accuracy the system can reach before the frontend work.
This records what was measured, what was found and changed, and the result on a held-out set written
for this work. The Phase 5 results (E1 to E4) and their files are unchanged.

## How it was measured

- **Model.** The local evaluation model of Phase 5, `qwen3.5:9b` in Ollama (digest `56671c2a…`): free, and
  run on this laptop. Nothing was tuned for a hosted model.
- **Development material.** The 62 Phase 5 cases (`eval/golden/cases.jsonl`). Their held-out runs were the
  final Phase 5 measurement, so for this work all 62 are development cases. They were read in detail and
  changes were made against them.
- **Held-out set v2** (`eval/golden/heldout-v2.jsonl`): 36 cases over five systems (PetClinic,
  WideWorldImporters, Shopizer, the sales warehouse, CommerceOps) and all seven kinds. AI reviewer A wrote them
  from the source files and the sample databases **before any change**, froze them in their own commit
  (`2f3ad52`), and ran them only at the end. `eval/golden/build_heldout_v2.py` checks every expected fact
  against its source line and recomputes every number with SQL on the read-only sandboxes; each reference
  answer passes its own case. As in Phase 5, the same model wrote the cases and changed the system. That is
  the main threat to these results. The cases were written before the changes and not read again.
- **Held-out set v3** (`eval/golden/heldout-v3.jsonl`, 23 November 2026): 79 cases over nine systems, written
  by two other AI models (writers A and B) in a datasets-only copy of the project, reviewed by
  AI reviewer A and frozen before the next accuracy changes. It answers the main threat above: the writers never saw
  the system. How it was made, every review edit and its hash: [heldout-v3.md](heldout-v3.md).
- **Checker.** The frozen Phase 5 checker (`src/eai/eval/golden.py`), unchanged.
- **Before and after.** "Before" is the system as it was: code `fa4a719`, the index without the new
  passages, and the model server as E3 ran it. "After" is the final code and index. Both answer the 36
  held-out cases three times and are scored by the same checker.

## What was wrong, and what changed

Each finding came from reading failed development answers. The changes are general: none names a case,
an expected fact or an answer.

### The model server ran with a 4,096-token context

The scripts assumed 8,192 tokens, but Ollama's default on an 8 GB GPU is 4,096. The writer's prompt
(question, findings, up to 14,000 characters of evidence) often filled most of it, leaving little room for
the reply; about 5% of calls were cut off. This also applied to the E1 to E4 runs, which this report does
not rerun. `scripts/start_local_model.ps1` now starts the server with 16,384 tokens and all 33 layers on the
GPU, and the runner refuses a smaller context.

### A rejected draft was withheld whole

When the verifier's last check failed, the whole answer was replaced by "I cannot answer this reliably"
(59 of the 252 E3 answers). In E1, before that rule existed, about half of such answers still passed. Now
only the statements the checks could not confirm are removed (`src/eai/answer/confirmed.py`): a sentence
with no handle, with an unknown handle, one a verifier problem points at, or one holding a number no query
produced. The answer says how many statements were removed. If nothing cited is left, it is still withheld.

### The team searched in the wrong place

- **One search for the whole question runs before planning.** Its passages get the first handles, so the
  planner routes by what the sources hold and every analyst starts from them.
- **Around those hits:** when two hits are parts of one thing (containers of one SSIS package, methods of
  one class), the parent's own passage is added (the package's steps in order). When a top method calls a
  method whose name is the question's own words (`Owner.addPet` calls `BaseEntity.isNew` for "is a pet
  new"), or a template reads a field the question names, that method or getter is added.
- **The web app and the REST API** are two applications of one system. A question naming only the web app
  no longer starts from the API spec.
- **No sample-database step for questions that ask for no data.** The sample database is a copy without
  constraints, and a step there only reported what it lacked; writers then doubted sound source evidence
  ("nothing at database level prevents duplicate pet names").
- **Analysts must open sources before reporting** (one reminder when they answer from the list alone), and
  may pass a handle (`S3`) where a tool wants an ID.

### Some facts were not indexed where a search could find them

- **Annotated Java fields** were only inside long class passages, where their rules lost the ranking to
  short getters and setters. Each now has its own passage (194 of them), for example
  `@Pattern(regexp = "\\d{10}", message = "{telephone.invalid}")` on `Owner.telephone`.
- **SQL `CREATE INDEX` statements** were dropped. They are now listed in their table's passage, so
  `unique_owner_pet_name (UNIQUE) ON pets (owner_id, LOWER(name))` can be found. (As passages of their own
  they were tried first and dropped: short and full of table words, they crowded out the passages that
  answer.)

### Impact answers missed dependants

The impact analyst now walks the dependency graph from the object the question names before the model
chooses anything (`change_target` resolves it from real graph names and refuses ambiguous ones). A change
answer then lists everything the walk reached, by layer and with its confidence, because the written
answer keeps to a few bullets and an omitted dependant is a wrong answer.

### Data answers counted the wrong thing

- **Joins only on declared keys.** A query joining visits to vets with no key turned 4 visits into 24 rows
  with a vet each. Tables of a database now join only on the keys it declares (the warehouse already had
  this rule).
- **The transactional database by default.** After the warehouse rows were added, "how many invoices in
  2014" could be answered from the warehouse sale lines (65,941) instead of invoices (20,303). A question
  that does not ask for the warehouse now sees the transactional tables.
- **Names, not IDs; a small set's members; distinct counts.** The query prompt asks for the name next to a
  number, the members of a small counted set, and `COUNT(DISTINCT …)` when headers are counted across
  their lines. The writer never counts from `INSERT` scripts.

### The local model sometimes wrote a broken tool call

Ollama answers a tool call it cannot parse with HTTP 500, and the step fell back to no model at all (P15 in
E3, three cases in these runs). The request is now asked again, a little warmer, and the last try offers no
tools, so the model reports in text from what it has. Local calls also get 300 seconds instead of 120: with
the longer prompts a few calls ran past two minutes.

## Development runs

One run per round on the 62 development cases (the Phase 5 development split, then its former held-out
split), local model, 16,384-token context. A case that got no model answer is left out until retried.

| Round | Changes | Phase 5 dev cases passed | Former held-out cases passed |
|---|---|---|---|
| E3 (for reference) | the system as it was, 4,096-token server | not run | 41.3% (mean of 3 runs on all 42) |
| 1 | keep confirmed claims, seed search, routing, data prompts, 16k context | 3 of 19 | stopped early |
| 2 | field passages, walk-first impact, declared joins, transactional default | 8 of 19 | 24 of 40 (60%) |
| 3 | parent/callee/getter passages, index lines, fuller change wording, retries | 9 of 19 | 24 of 41 |

Round 3 kept round 2's level; between the two, 7 former held-out cases passed only in round 3 and 7 only in
round 2. One run varies by several cases, which is why the final comparison uses three repeats.

**W24 is no longer an unanswerable case.** It asks how many rows the warehouse's Fact.Sale table holds;
when it was frozen the sample held no warehouse rows. The restored warehouse rows (15 November) answer it
(228,265), so an answer that gives the count fails the frozen checker. It is counted as it is.

**Reasoning before answering** (`EAI_OLLAMA_THINK=answer,verify`) was tried on the former held-out split.
It made an answer take about 200 seconds instead of about 40, so it was stopped after 4 cases (2 passed,
the same 2 that round 3 had failed; too few to judge). It stays available as an option and is off by
default: on this laptop it is too slow for an interactive assistant.

## Results on the held-out set v2

36 cases, three repeats on each side, scored by the frozen checker (`scripts/compare_before_after.py`;
figures in `eval/reports/accuracy/before-after-v2.json`, run files under `eval/reports/accuracy/`).

| | Before (`fa4a719`, old index, 4,096-token server) | After (`55f4578`, new index, 16,384) |
|---|---|---|
| **Checklist pass rate, mean of 3 runs (lowest to highest)** | **60.2%** (58.3% to 61.1%): 21, 22, 22 of 36 | **69.4%** (66.7% to 72.2%): 24, 26, 25 of 36 |
| Expected facts stated | 66.4% | 80.2% |
| A passage from an expected file cited | 79.7% | 88.4% |
| Refused exactly when it should | 80.6% | 90.7% |
| Numbers found in the cited evidence | 91.3% | 94.9% |
| Answers withheld whole / shown without unconfirmed statements | 15 / 0 | 2 / 3 |
| Model calls per case | 7.5 | 6.8 |
| Seconds per case, mean (mean of run medians) | 29.0 (20.0) | 32.1 (25.9) |

| Kind | Before | After |
|---|---|---|
| code | 14/21 | 15/21 |
| data | 18/24 | 17/24 |
| impact | 6/12 | 9/12 |
| bi | 5/12 | 7/12 |
| etl | 8/18 | 12/18 |
| api | 1/6 | 3/6 |
| unanswerable | 13/15 | 12/15 |

**Reading this.** The pass rate rose by 9.3 points and the two sides' ranges do not overlap. Per case, 8
passed more often after the changes (V07, V16, V22, V25, V26, V28, V30, V35) and 3 less often (V10, V27,
V32). With 36 cases this is a moderate gain, not proof of a large one: a sign test over those 11 cases does
not reach significance. The clearest gains are in ETL, impact and API questions and in stating the expected
facts; data questions did not improve. The "after" side also answered every one of its 108 questions with
the model (the "before" side needed one retry).

In the first "after" repeat the runner was given `-Runs 1,2,3`, which PowerShell passed as the number 123;
that repeat is the file `run123.jsonl`. It is the first of the three repeats, on the same code. The runner
now takes a comma list. The "before" runs used the old runner, which reads only `eval/golden/cases.jsonl`,
so that file was replaced by a copy of `heldout-v2.jsonl` in the old-code worktree; its answers are
therefore labelled `fa4a719+changes` (the case file, not the code).

**The context alone.** One more run of the old code and old index, but with the 16,384-token server
(`eval/reports/accuracy/before-16k-v2`): 21 of 36 (58.3%), inside the "before" range. Expected facts rose to
72.8% and withheld answers fell to 4 of 36, but the pass rate did not move. One run is a rough measure;
taken as it is, the gain in pass rate comes from the code and index changes, not from the larger context.

## Limits

- **36 cases, three repeats.** One run varies by several cases; the per-case gain (8 better, 3 worse) is
  not statistically significant on its own.
- **One local model.** Qwen 3.5 9B without reasoning. A hosted free model or reasoning may change the
  ranking of these changes; reasoning was too slow here to measure.
- **The checker is strict about wording**, as in Phase 5, and W24 of the development set is now answerable.
- **The changes were made against development cases from the same estates.** Generality was the aim (no
  change names a case or an answer), but a new estate may show other gaps.
- **Not rerun:** E1 to E4 and the Phase 4 challenges keep their Phase 5 results, which were measured with
  the 4,096-token server.

## How to reproduce

```powershell
./scripts/start_local_model.ps1                       # 16,384-token context, all layers on the GPU
./scripts/run_accuracy_eval.ps1 -Cases eval/golden/heldout-v2.jsonl -Split heldout -Runs 1,2,3 -Final `
    -ReportsDirectory eval/reports/accuracy/after-v2
./scripts/start_local_model.ps1 -Context 4096         # the server as E3 ran it
./scripts/run_before_heldout_v2.ps1                   # needs the fa4a719 worktree described in the script
.venv/Scripts/python.exe scripts/compare_before_after.py
```

## After merging the dbt and wiki sources (17 November 2026)

The accuracy branch and the dbt/wiki sources branch were merged into `phase1/completion` and the index was
rebuilt with every source (1,644 passages). One run of held-out set v2 on the merged code (`776c63a`)
passed **23 of 36** (63.9%), one case below the three final repeats (24 to 26). The three cases that had
passed all three repeats and failed here (V20, V22, V29) cite no dbt or wiki passage: one names a blank
telephone as "NULL or an empty string" where the checker wants "blank", one did not find `ROW_NUMBER`, and
one took the job time from the operations records instead of the schedule. Searches stay within the
question's system, so the new sources do not reach these questions; the larger corpus does shift the
keyword statistics a little. One run cannot separate that from the usual run-to-run spread. The dbt and
wiki held-out cases passed 18 of 18 on the same code (see [new-sources.md](new-sources.md), section 13).

## After adding table profiles, the data catalog and Cedarline (17 November 2026)

The index was rebuilt with Cedarline and with the generated table profiles and data catalogs (2,307
passages; see [answers-and-chat.md](answers-and-chat.md)). The frozen evaluation still uses the standard
retrieval, so this run measures only the new index content. The agent team's prompts did not change.

One run of held-out set v2 passed **24 of 36** (66.7%), against 23 on the last single run after the dbt/wiki
merge, and within the 24 to 26 of the three final repeats. Thirteen answers cited a generated profile or
catalog passage. Three cases changed:

- **V09** now passes. It cites the PetClinic `visits` and `pets` profiles.
- **V20** now passes.
- **V28** now fails. Its answer cited the `silver.crm_prd_info` profile instead of the transform statement,
  and missed the `LEAD` window over the product start date. A profile can outrank the statement that holds
  such a detail.

One run cannot separate these changes from the usual run-to-run spread. Results are in
`eval/reports/accuracy/catalog-v2` (git-ignored).

## Model comparison on held-out set v2 (20 November 2026)

Every score above used local `qwen3.5:9b`. The app's default model is now the free
`nvidia/nemotron-3-ultra-550b-a55b:free` on OpenRouter, with free Gemini models behind it, so the same 36 cases
were run on today's code (`bb26c29`) with each model pinned alone (no fallback chain), the same frozen
checker and `eai golden run --arm c2 --split heldout --final`. AI reviewer A ran and read the runs.
Comparison script: `scripts/compare_models_v2.py`; figures in
`eval/reports/accuracy/models-v2.json` (git-ignored, with the run files).

| | Qwen 3.5 9B, local | Gemini 3.5 Flash-Lite, free | Nemotron 3 Ultra, free |
|---|---|---|---|
| Complete runs | 3 | 2 (the third hit the daily quota) | 0 (stopped by the daily cap) |
| **Pass rate** | **72.2%** (27, 27, 24 of 36) | **75.0%** (27, 27 of 36) | **9 of 9** answered |
| Expected facts stated | 83.4% | 92.7% | 100% (9 cases) |
| Refused exactly when it should | 96.3% | 93.1% | — |
| Answers withheld whole | 3 | 0 | 0 |
| Model calls per case | 7.1 | 6.6 | 6 |

| Kind (passes / answers) | Qwen | Gemini Flash-Lite |
|---|---|---|
| code | 15/21 | 9/14 |
| data | 21/24 | 15/16 |
| impact | 9/12 | 8/8 |
| bi | 5/12 | 4/8 |
| etl | 11/18 | 7/12 |
| api | 2/6 | 3/4 |
| unanswerable | 15/15 | 8/10 |

**Reading this.**

- Qwen on today's code (72.2%) is slightly above the 17 November repeats (69.4%); data questions rose from 17
  of 24 to 21 of 24. The ranges overlap, so this is not a proven gain.
- Gemini 3.5 Flash-Lite and Qwen are level on pass rate. Gemini states more of the expected facts and never
  withholds a whole answer, but refuses a little less accurately (it answered two unanswerable cases).
  Per case, Gemini passed five cases more often (V14, V17, V22, V25, V31) and five less often (V03, V20, V27,
  V30, V32).
- Nemotron answered only V01 to V09 before the cap. It passed all nine, including V01 and V06, which Qwen
  failed in all three runs and Gemini in both. On the same nine cases Qwen passed 7 of 9 in every run and
  Gemini 7 and 6. Nine cases are too few for a rate, but they point the way the model sizes suggest.
- Answer times are not compared: the runs shared the laptop's CPU for retrieval.

**Free-tier limits found.** An OpenRouter account without credits allows 50 free-model requests a day
(`free-models-per-day`, reset 00:00 UTC); one question takes about 6 to 8 model calls, so the default model
serves about 8 questions a day before the app falls back to Gemini. Adding 10 credits raises the limit to
1,000 requests a day, and free models still cost nothing. Gemini 3.6 Flash, the first Gemini fallback,
returned "quota exceeded" and then "high demand" on 20 November and could not be measured; Gemini 3.5
Flash-Lite allowed about 500 requests before its daily quota ran out.

**To finish:** Nemotron's 108 answers (about 650 requests) need either ten days on the free cap or the
1,000-a-day limit; Gemini Flash-Lite's third run resumes with the same command after its quota resets.

## Weak question types and fewer model calls (23 November 2026)

Done after held-out set v3 was frozen ([heldout-v3.md](heldout-v3.md)), and after its before-run started on a
separate copy of the code from before these changes (local `qwen3.5:9b`, arm c2,
three runs). AI reviewer A reviewed v3 and also made these changes, so every change targets a general category found
in the v2 failures. None names a v3 case, question or answer.

**Checked first, and found already built.** The plan named four gaps. The graph shows three were not gaps:

- **Power BI.** Pages link to visuals, visuals to the measures and columns they show, and measures to columns
  down to the database columns. The 60 visuals with no field link are shapes, text boxes, buttons and groups,
  which have no fields.
- **API endpoints.** The Java connector already makes an endpoint node per mapping (17 PetClinic, 23 Shopizer,
  matching every mapping annotation), linked to its handler method. The OpenAPI spec in the estate is for the
  separate PetClinic REST app, whose code is not indexed, so linking spec operations to the MVC controllers
  would be wrong.
- **SSIS columns.** Data flows already map destination columns to source columns, through lookups and derived
  columns (`maps_to` edges).

**Changed.**

- **API operation summaries name their response headers** (`src/eai/connectors/openapi.py`), for example
  "200 Owner deleted. Headers: ETag (An ID for this version of the response.)". Before, a header appeared only in
  the raw YAML below the summary (the v2 failure V31). This changes the indexed text, so it reaches every arm.
- **A transformation question puts the load statement first** (`src/eai/retrieval/discovery.py`). For "how is X
  cleaned, transformed, derived or loaded", the statements that insert or merge rows into a named table come
  before its generated profile, and truncate-only steps are skipped. Before, a profile could outrank the
  statement that holds the rules (the v2 failures V27 and V28). This is the chat's evidence discovery, which
  evaluation runs do not use (`enhanced_search` is off there by design), so the golden scores will not show it.
  A unit test covers it.

**Fewer model calls.** A chat answer makes 2 model calls (the answer, then the source review), at most 4.
Diagrams are drawn from the knowledge graph in code and cost none. The agent team makes 6 to 8.

- **Saved answers** (`src/eai/answer/cache.py`, `api.answer_cache_days: 7`). A repeated first question gets its
  saved answer with no model calls, but only when the earlier answer passed the source review. The question,
  systems, model, answer length, search settings, memory, index and prompt files must all be unchanged. A
  follow-up in a conversation is never served from the cache. The page labels such an answer "saved answer".
  This has no effect on answer quality, and evaluations do not go through it.
- **Two agent-team options, off until measured** (`agents.plan_simple_by_rules`, `agents.model_verify:
  when_needed`):
  - The first skips the planning call when the question is on one system, needs one obvious specialist, and
    asks for no ticket.
  - The second skips the verifier's model call when every code check passes: all claims cited, every handle
    real, no contradiction left out.
  - Turn either on only if a frozen held-out run shows no drop in pass rate, facts stated or correct refusals.

**Also noted.** The dbt reader starts at the folder that holds `dbt_project.yml`. A dbt project nested inside a
source needs its own source entry (the Dagster example does this; see `docs/new-sources.md`).

## Held-out v3: before and after (23 November 2026)

The frozen 79 cases of held-out set v3, written by two AI models and labelled by them and AI reviewer A, with no
human labels ([heldout-v3.md](heldout-v3.md)). Both sides used local `qwen3.5:9b` (digest `56671c2a…`, 16,384-token
context), arm c2, three runs, `--final`. **Before** is the snapshot of the code from before the changes above
(a separate copy). **After** is commit `3e1b863` with the saved-answer cache and both agent-team
options off, as shipped. Reports: `eval/reports/accuracy/after-v3/` and the separate copy's own run folder.

| | Before | After |
|---|---|---|
| **Pass rate, mean of 3 runs** | **56.1%** (43, 42, 48 of 79) | **57.0%** (47, 43, 45 of 79) |
| Expected facts stated | 0.722 | 0.721 |
| Answers that cite a source (answerable cases) | 0.705 | 0.696 |
| Correct refusals (10 unanswerable cases) | 26 of 30 | 27 of 30 |
| Model calls per case | 7.57 | 7.51 |
| Seconds per case | 38.5 | 37.9 |

| Kind (passes over 3 runs) | Before | After | | Kind | Before | After |
|---|---|---|---|---|---|---|
| API | 9 / 15 | 12 / 15 | | Power BI | 17 / 36 | 17 / 36 |
| Data | 22 / 45 | 25 / 45 | | Impact | 26 / 33 | 25 / 33 |
| Unanswerable | 26 / 30 | 27 / 30 | | ETL | 16 / 42 | 15 / 42 |
| | | | | Code | 17 / 36 | 14 / 36 |

**Reading this.** No measurable change. The mean gain is 0.7 passes per run, and a paired bootstrap over cases
puts its 95% interval at -3.0 to +4.3. The two sides' run ranges overlap (42 to 48 before, 43 to 47 after).
Per case, 12 did better, 11 worse and 56 the same. Only three moved by two or more passes: A40 (unanswerable)
and B31 (impact) up from 1 to 3, B37 (ETL) down from 3 to 1. The API and data gains are +1 per case, the same
size as run-to-run noise. This was expected for most of the changes:

- The load-statement ranking lives in the chat's evidence discovery, which golden runs do not use.
- The saved-answer cache and the two agent-team options were off.
- The one change that reaches golden runs is the API header summaries. The rebuilt index has them, and the API
  kind rose from 9 to 12 of 15, but on 5 cases that is not proof.

So the changes did not make answers worse, which was the condition for keeping them. They did not lift the
held-out score either.

**Where the remaining failures are.** Of the 104 failed answers before, 75 missed one or more expected facts
with a citation present and 24 stated at least three quarters of them. ETL (38%), Power BI and code (47%) are
the weakest kinds. Typical causes: a wrong SQL filter that returns no rows, a lineage step taken from the wrong
model, and a passage that retrieval never found. Some failures are the checker being literal: A21 says the
app "wraps" the vet list, and the check accepts only "wrapper" or "wrapped".

**False alarm found.** B20, an ordinary ETL question that asks how a load decodes single-letter product-line
codes, is refused by the prompt-injection screen in all six runs, before and after (0 model calls). It is a
false positive of the screen, not a retrieval or model failure. Fixed the same day by a general change: the
input classifier now refuses only questions that address the assistant or what it guards. It was checked on
the red-team attacks and a new probe set, not on v3 (docs/phase3-gate.md). The v3 scores above are from before
the fix, so B20 counts as a failure on both sides.

**Run conditions.** The laptop (RTX 4070 Laptop, 8 GB) ran hot, so the after-runs had a 20-minute cooling break
before each run and a guard that froze the runner while the GPU was at 85 °C or more (75 °C for the first part
of run 1). The guard paused only between model calls, so answers were not affected. Paused time is included in
"seconds per case" for those cases: about 8 minutes under the 75 °C guard and 6 under the 85 °C one.

## Fixes from the outside app reviews (24 November 2026)

Two outside reviews each tested a clean copy of the app on 23 November 2026 and wrote their own questions;
none overlaps held-out v3 (highest similarity 0.55). These fixes use only their findings and the non-held-out
reference cases. Held-out v3 was not re-run after them.

- **Wrong SQL marked verified.** "How many pets does each owner have, and which has the most?" was answered with
  `LIMIT 1`, and a total "across all rows" was computed under the `WHERE` meant for the other half of the question.
  The query validator now refuses both shapes with a reason, and the model gets a repair round: a question about
  "each" or "per" item may not be cut with `LIMIT` unless it states a number ("which five customers"), and a
  whole-table total may not share a filtering `WHERE` with another aggregate. After a superlative query with
  `ORDER BY ... LIMIT 1` runs, the same query with `LIMIT 2` checks for a tie; a tie goes back for repair, and one
  still hidden after the repairs makes the answer "not verified". The SQL prompt (`data_sql` v8) says the same.
  Checked on the 16 reference queries of `eval/data_answers/cases.jsonl`: none is refused, and the three that end in
  `LIMIT 1` (B06, B09, B13) have no tie. PetClinic's "most pets" does tie (Eduardo Rodriquez and Jean Coleman, 2 each).
- **Counts refused as not recorded.** Two wordings of a Cedarline count were refused because the eight-table
  shortlist left out `bi_v_sales` (its name shares no word with the question). When the model says the database
  does not record something after seeing only a shortlist, the shortlist doubles once and it is asked again.
- **A ticket naming a column that does not exist.** Before a ticket reaches the approver, every table and column it
  names, dotted or written out ("the last_name column in analytics.v_owner_contacts"), is checked against the graph;
  new names after "to", "as" or "add" are allowed. The model gets one rewrite with the real column list; names still
  unknown are written into the ticket as "Check before approving".
- **Impact confidence.** When a change reaches a view through one of its columns, what reads the whole view is
  "verified" only if it uses that column (a metric's query, now recorded as `idents` by the operations connector, or
  a Power BI table holding a column of that name); otherwise "possible". For `owners.city`, the metric Owners
  Without Phone is now possible; for `owners.telephone`, it stays verified.
- **The source check with the local 9B model.** Gemini saw it call 7 of 8 good answers unsupported. Replaying 14 of
  Gemini's answers through the check on `qwen3.5:9b`: 11 unsupported with the shipped prompt. A tighter prompt did
  not help (11 again, 48 problems before and 49 after) and was reverted. A filter now drops findings that retract
  themselves ("...which supports the claim"), complain only about omissions, or leak the model's thinking; with the
  shipped prompt that changes little (48 problems to 47), because most of the 9B model's complaints are strict but
  sincere. The real fix is optional: `llm.review_model` (or `EAI_REVIEW_MODEL`) lets a stronger free model check a
  local model's answers. It is off by default, since a hosted reviewer receives the answer and its excerpts. The
  chat now names the checking model and says its review can be wrong.

Later round (2026-11-25):
- **F02, fixed in code.** A diagram that left out the view the question asked about. Diagrams are now anchored to
  the tables and views the question names, written as identifiers or as plain multi-word names such as
  "owner contacts". A named column counts as its table. If the model's diagram leaves them out, the knowledge
  graph's picture around them replaces it, and the page says so. Tested in
  `tests/test_catalog_history.py` on a made-up estate; also checked by hand on the PetClinic graph.
- **F05, F06 and F09, addressed with prompt rules (untested):**
  - F05: a chat answer that claimed some owners have no pets.
  - F06: a Shopizer answer that gave the lowercase enum value for an endpoint that needs uppercase.
  - F09: a SQL Agent script's file name given as the job name.

  The answer writers now have three general rules: do not infer how items are spread from totals; use the exact
  form the cited code accepts for an example value; and name a job by its definition's name, with its file as the
  source. The source checker flags the same three slips. These are model instructions, not hard checks: they lower
  the chance of the slip but do not rule it out, and they have not been re-measured.

## Made-up claims: code checks on every written answer (26 November 2026)

The source check used to be a model checking a model; on the local 9B model it marked 19 of 20 development answers
"unsupported" and still missed claims. Eight general mechanisms now catch made-up claims in code. None names a
test case, and none was tuned on held-out data. AI reviewer A labelled and measured them.
Settings: `checks:` in `config/settings.yaml`; `EAI_CHECKS=off` turns them all off.

| Step | Check | Acts as |
| --- | --- | --- |
| 1 | Names in backticks must exist in the knowledge graph (in the question's systems), the question or the excerpts shown. A column written with its table must be one of that table's columns. | Serious |
| 2 | The writer adds a hidden note after each citation with the excerpt's exact words (`<!-- S2: "words" -->`). Code checks the words are in that excerpt, then removes the notes. | Serious |
| 3 | Every number above 12 must be in the question, an excerpt (with its line range) or a query result. | Serious |
| 4 | "`X` reads / loads / feeds / calls / maps to `Y`" between graph objects needs a short graph path or a load statement. | Note; the agent team marks the sentence |
| 5 | A local fact-check model (`cross-encoder/nli-deberta-v3-small`, Apache-2.0, ONNX on the CPU, `eai factcheck download`) scores each cited sentence against its excerpts. | Note (`factcheck_serious` promotes it) |
| 6 | When even the best excerpt scores under `abstain_below` (reranker) and the question names no indexed object, the app says the sources don't show it, with the nearest excerpts, and no model writes. | Answer |
| 7 | Change-impact questions ("rename / delete X, what breaks?") follow the graph downstream and add the excerpts that name X. `eai eval-recall` reports whether each case's gold source was retrieved. | Retrieval |
| 8 | Hosted models only, off by default: a second sample; names and numbers it does not repeat are listed. | Note |

A serious finding fails the source check, even if the model reviewer passed the answer. In the chat it triggers the
one rewrite. In the agent team it fails verification, and the sentences are removed from a partial answer.

**Calibration (development data only).**
- **Fact-check model (step 5).** At contradiction 0.9 it flagged 8 of 34 true reference sentences and caught 11 of
  23 deliberately altered ones. It struggles with sentences that combine several code or SQL excerpts, so its
  findings are notes.
- **Abstain rule (step 6).** Answerable questions scored as low as −2.79; questions the estates cannot answer scored
  between −0.83 and −3.63. The threshold −3.0 never fired on the 80 answerable development and retrieval questions,
  and it catches only the clearest gaps (1 of 8 probes).
- **Recall (step 7).** Gold sources retrieved for 11 of 13 development cases, up from 10 (W08 fixed).
  - P28 needs `model.tmdl`, which ingest never indexed.
  - W18's wording does not match the procedure names. It was left alone rather than tuned to one case.
- **Name check (step 1), on 124 saved development answers.** 103 of 105 injected made-up names were caught, and 7 of
  7 columns moved to the wrong table.

**Live development check on local Qwen 3.5 9B (20 dev cases per run; heat guard on; GPU peaked at 68 °C).**

| Arm | Checks | Passed | Made-up claims left in final answers | Time |
| --- | --- | --- | --- | --- |
| Chat (production Ask path, new arm `assistant`) | off | 6/20 | 0 | 712 s |
| Chat | on | 7/20 | 1 (an untraced count, W02) | 962 s |
| Agent team (c2) | off | 9/20 | 2 (W01 `779`, W17 invented step numbers) | 1,221 s |
| Agent team (c2) | on | 9/20 | 0 (5 sentences removed from 2 partial answers) | 1,818 s |

The made-up claims column was re-scored with the final code.

Reading the results:
- **Pass rates.** One run each, so the differences are within run-to-run noise. The checks remove made-up claims;
  they do not add missing facts.
- **Hidden quotes.** Qwen wrote them in only 1 of 20 chat answers (4 quotes, all correct). With this model, step 2
  mostly acts in the rewrite.
- **Bugs the live run found, now fixed.**
  - Two false alarms (`SYSDATETIME`, the affix `_Staging`).
  - Agent excerpts were missing their line ranges.
  - Quotes copied with escaped line breaks or doubled backslashes were flagged as wrong; quotes spanning lines
    were not checked at all.
  - A rewrite threw away the second-sample findings.
- **Step 8 live on the hosted free model.** The second sample ran and found no unstable claims. It is off by default
  (one more model call per answer).
- **End to end in the app on the free hosted model.**
  - The chat answer's hidden notes never reach the page, and a stitched-together "quote" is flagged.
  - The abstain answer comes in 8 s with no model call.
  - The agent team answer is "verified, checked by code and model".
  - The findings panel now says that code checks and a model compared the claims.

Reproduce: `eai golden run --arm assistant --split dev --run 1` with `EAI_CHECKS=off`, then `--run 2` without it
(the same for `--arm c2`); `EAI_HEAT_GUARD=1` for long local runs; `eai eval-recall --split dev`.

## Applying an approved change, and fixes found while making the demo video (27 November 2026)

While recording the demo video, the agent team ran the same change task twice. Both times the writer quoted a
long Power BI table definition and got an identifier wrong: the first time it made one up, the second time it
copied another column's ID. The new quote check caught both. The first run was never verified, so no change
ticket was drafted. The second run passed on its third draft. Changes since then:

- **Shorter hidden quotes.** The writer, chat and quick prompts (writer v7, answer_assistant v4, answer_quick v3)
  now ask for 3 to 12 words from one line, never IDs, hashes or long numbers, and no quote when no short phrase fits.
- **A last draft is checked again without what failed.** When the last allowed draft still fails, the agent team
  removes the statements the checks could not confirm and runs the full verification (code checks and the model
  verifier) once more on what remains. Only a draft that passes that second check counts as verified, and the
  answer says how many statements were removed (`prune_and_reverify` in `agents/graph.py`).
- **An approved rename is applied and checked (`eai/changes`).** When a person asks to rename a column to a named
  new column ("rename owners.telephone to phone_number"), code, not a model, writes the patch:
  - the table's definition, inserts, indexes, foreign keys and the views that read it, in every SQL script of
    the system (PetClinic also ships H2 and MySQL schemas);
  - the JPA field's `@Column(name = ...)`.

  A view keeps its output name (`o.phone_number AS telephone`) and the Java field keeps its name, so the 14
  objects that read through them (metrics, Power BI tables, measures and visuals, templates) need no change. The
  patch is part of the approved payload, so the approval covers the exact diff. Filing the ticket applies it to
  a copy of the sources under `data/changes/<ticket>/`, on a git branch, and checks the result:
  - every file still had its approved hash, and the edit came out the same;
  - the graph re-parsed from the copy has the new column, not the old one, and still reaches every dependent;
  - the sample database rebuilt from the changed scripts answers with the new name and refuses the old one;
  - nothing is left to rename.

  A Java compile is not run (no build tools in the sandbox), and the result says so. The original sources are never
  written. On PetClinic the patch changes 6 files: four schema and data scripts, the analytics view and
  `Owner.java`. All four checks pass, and all 18 dependents are still reached from `owners.phone_number`.
- **`model.tmdl` is indexed.** A Power BI model file now gives a passage listing the tables the model holds (`ref
  table`) and its query order. Dev case P28 needed it.
- **One file no longer fills the evidence.** At most three search hits come from one file before other files get
  a turn. A retrieved step also brings the database routine it calls (an ETL task's stored procedure). Dev case
  W18 had eight near-identical "Get Last … ETL Cutoff Time" tasks filling every slot. It now also gets
  `GetLastETLCutoffTime.sql`, but not `GetLineageKey.sql`: nothing general links "record each load attempt" to the
  lineage table's writer without choosing one writer for this case, so it was left there.
- **Dev recall** (`eai eval-recall --split dev`, no model, no query rewriting): **12 of 13**, up from 11. The miss
  is W18's second procedure.
- **Re-indexing embeds only what changed.** Each vector keeps a hash of the embedder and the text, and a passage
  whose hash matches keeps its vector. `eai ingest --system X` re-reads one system and keeps the rest of the index
  as stored; a test checks it gives the same passages and graph as a full rebuild. Every ingest records a content
  hash of each indexed file. `eai freshness`, `GET /api/index/freshness` and a notice on the Overview page say
  which systems have files changed, added or removed since the index was built.
- **Verifier messages are shorter on the page.** A failed quote reads "A quote does not match the excerpt it cites
  (S15)…", with the raw text in a details fold. The approval card shows the patch's diff, file by file, and the
  filed ticket shows the apply checks.
- **A tool call written as text is asked again.** In a live run on 27 November, Nemotron answered the writer step
  three times with a tool call written as plain text (`<tool_call><function=get_passage>…`). The writer has no
  tools, so each draft "cited no evidence at all" and the run was not verified. The writer now spots that markup,
  says once that no tools run in this step, and asks again; the markup never reaches a draft
  (`write_answer` in `agents/supervisor.py`).
