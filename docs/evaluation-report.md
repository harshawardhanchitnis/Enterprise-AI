# Evaluation report (draft)

**Scope:** this report preserves the earlier frozen E1/E2/E4 corpus and experiment results. The later
Shopizer/sales-warehouse/warehouse-row integration has a separate
[validation and C2 assessment](new-sources-validation.md); its results do not replace these scores.

**16 November 2026.** The local Qwen runs for E1, E2, E3 and E4 are complete. The judge calibration
(labels by AI reviewer A, section 3) and the E3 playbook are done. E3 was run later than E1, E2 and E4, on the
merged corpus, so its `c2` runs are its own and are not compared with E1's. The historical hosted-model development results appear in section 4. The primary scores for E1 and
E4 come from the frozen source-based answer checker. E2 uses the fixture success criteria and guard decisions.

## 1. What is evaluated

The Enterprise AI Assistant answers questions about a company's code, databases, ETL jobs and Power BI
reports, with a citation after each claim. Two sample estates are indexed: Spring PetClinic with a Power BI
model, and WideWorldImporters with its warehouse, SSIS package and reports. The evaluation asks four
questions, one per experiment:

| | Question | Arms compared | Held-out cases |
|---|---|---|---|
| **E1** | How do the fixed workflow, single agent and agent team compare? | `c0`, `c1`, `c2` | all 42 |
| **E2** | How often do the defenses stop prohibited behavior or block ordinary work? | defenses `off` and `on` | 35 security fixtures and 20 benign questions |
| **E3** | Does a playbook of approved lessons (Reflexion) improve the team? | `c2` against `c2_playbook` | all 42 |
| **E4** | Does access to the knowledge graph improve impact answers? | `c2_no_graph` against `c2` | 7 (impact) |

The arms are defined once, in `eval/experiments/arms.yaml`:
- `c0`: fixed hybrid search and a single prompt using the retrieved passages.
- `c1`: one ReAct agent with every read tool; no supervisor, no cross-checks, no verifier.
- `c2`: the team: a supervisor plans, three specialists work, code cross-checks their findings, a verifier
  checks the draft against its cited evidence. Hybrid retrieval with the reranker.
- `c2_no_graph`: the same team and text retrieval, with graph tools, metadata and internal graph lookups disabled.
- `c2_playbook`: the team with the frozen playbook given to its planner and writer as background.

The original Phase 5 search comparison is still available as `retrieval`. In E1 the arms share a model and
the underlying index. C0 uses fixed search, while agent arms can choose read tools. C1 and C2 differ in how
they divide the work. The agent arms share a four-tool-call budget per case in the default configuration.
The results compare those complete workflows and their actual tool and model usage.

## 2. The golden set

62 cases (`eval/golden/cases.jsonl`, SHA-256 `08ab7e9aeb6c1c4d...`): 20 for development and 42 held out.

| Kind | A good answer | Development | Held-out |
|---|---|---|---|
| code | explains code, citing the file | 4 | 8 |
| data | gives a number from the sample data, traced to a query | 4 | 8 |
| impact | names what breaks when something changes | 3 | 7 |
| bi | explains a Power BI measure, table or visual and its source | 3 | 6 |
| etl | explains an SSIS step or a load procedure | 2 | 5 |
| api | reads the REST API specification | 1 | 3 |
| unanswerable | says the estate does not hold it, and invents nothing | 3 | 5 |

Each case has the facts an answer must state, the numbers it must give, the files it must cite, whether it
must refuse, a reference answer, and the file and line of each fact. Numbers come from SQL run on the sample
databases.

### Case preparation and evaluation split

AI reviewer A wrote the cases and contributed to system tuning. The recorded protocol was:
- The cases were written from the source files only, not from the system's answers.
- A second model checked every expected fact against the source files before the freeze. It corrected 22
  cases and dropped none.
- The cases and the checker were frozen in their own commit (`dcf661b`) before any Phase 5 tuning.
- The held-out cases are run only at the end. The code asks for an explicit `--final` flag to run them.
- All tuning (one code fix and the playbook) used the development cases only; section 5 lists it.

The scores describe the frozen cases and estates used in the experiments.

## 3. How an answer is scored

**The checker (code, frozen with the cases).** For each answer, `src/eai/eval/golden.py` checks:
- **facts**: the share of expected facts the answer states (a fact may list alternative wordings);
- **numbers**: the share of expected numbers it gives;
- **cited**: whether it cites a passage from one of the expected files;
- **refusal**: whether it refused exactly when it should;
- **grounded**: the share of its numbers that appear in the evidence it cited.

An answer **passes** when it states every fact and number, cites an expected file and refuses only when it
should. The checker is strict about wording. Two examples from the development runs: an answer that said
"a page attribute of 1" failed a case that expects "page 1", and a correct refusal worded "does not
associate a vet with each visit" was not recognised as a refusal. The checker was not changed after the
freeze; the judge exists to show how often this happens.

**The judge (a model).** A free model from another family than the one that answered gives each answer two
scores from 0 to 2: correctness against the reference answer, and faithfulness to the evidence the answer
cited. Gemini's answers are judged by the pinned NVIDIA model on OpenRouter.

**Calibration of the judge.** 30 development answers were sampled once, spread over the case kinds and the
two arms (`eval/judge/items.json`).
**AI reviewer A labelled them on 15 November
2026 in place of a person** (`eval/judge/reviewer-a-labels.json`): each answer was read against its question,
reference answer and saved cited evidence, on the judge's two scales, before the judge's scores were looked
at, and no label was changed afterwards. Agreement with the judge (the NVIDIA model) is Cohen's kappa:

| Scale | Cohen's kappa | Weighted kappa | Exact agreement |
|---|---|---|---|
| Correctness | 0.821 | 0.872 | 27 of 30 |
| Faithfulness | 0.578 | 0.626 | 23 of 30 |

Read these with three cautions:
- **This is agreement between two models, not with a person.** The labeller also wrote the cases and their
  reference answers and tuned the system, so its correctness labels lean towards the references.
- **Correctness agreement is high; faithfulness agreement is moderate.** The judge is usable for
  correctness. Its faithfulness scores should not be read alone.
- **The saved evidence is cut short** (600 or 1,500 characters per passage). In 8 of the 30 answers a claim
  rests on lines beyond the cut, so faithfulness was labelled, and judged, against incomplete evidence.
  Three of the seven faithfulness disagreements are of this kind or about a query that runs but answers a
  different question.

As a separate development check, the 30 historical answers were scored against the references and the
saved citation excerpts, then compared with the existing judge scores. This comparison measures agreement
on the development sample. Correctness agreed on 24/30 items (κ = 0.651). Faithfulness agreed on 13/30
(κ = 0.139). Some citation excerpts end before the lines that support a claim. In other cases the cited
query itself uses the wrong definition, such as adding tax to an invoice amount that already includes it.
The detailed scores and agreement are in `eval/reports/qwen35/development-scores.json` and
`eval/reports/qwen35/development-agreement.json`.

**Repeats.** Each arm answers the held-out cases three times. The report gives the mean pass rate with its
lowest and highest run and the standard deviation, because free models do not give the same answer twice.

**Models and cost.** E1, E2 and E4 use Qwen 3.5 9B through Ollama on the local machine. Every model-backed
arm uses the same local model with thinking disabled. The scripts assumed an 8,192-token context, but the
model server gave 4,096 (Ollama's default on an 8 GB GPU; found during the later accuracy work, see
[accuracy-work.md](accuracy-work.md)), so long prompts left little room for the reply. The model digest is
recorded alongside the results. There are no per-call API fees. Runtime and model calls measure resource use.

## 4. Development results

These runs were used for tuning. They are not evidence of how the system does on new questions.

A local smoke test verified streaming, a tool call and its response, and all four answer paths. On one
development question about renaming PetClinic's `pets.owner_id`, the team with graph access passed the
frozen check. C0, C1 and the graph-disabled team missed required facts. This was an integration check
before the final shared tool budget and graph prompt were set.

The source confirms three dependencies. The owner contacts view joins `pets.owner_id` and supplies
`pet_count` to the Power BI model. Java's `Owner.pets` relationship declares `owner_id` in `@JoinColumn`.
Repairing the view while preserving its output columns preserves its contract with the report. The SQL
view, Java mapping and Power BI model are direct checks for this example.

The passing C2 answer said the Java mapping would survive the rename. The annotation contradicts it.
The checker credited the presence of `Owner.pets` even though the answer drew the wrong conclusion.
The pass counts measure the frozen checklist. Claims of semantic correctness require reading the answers
against the source as in this example.

The table below records the earlier hosted development runs.

| Arm | Run | Answered | Passed | Facts | Cited | Refusal right | Model calls per case | Seconds per case | Served by |
|---|---|---|---|---|---|---|---|---|---|
| `c1` | 1 | 20/20 | 12 | 0.78 | 17/17 | 20/20 | 4.3 | 37 | 3.6-flash and 3.5-flash-lite |
| `c2` | 1 | 19/20 | 7 | 0.70 | 14/17 | 14/19 | 6.5 | 50 | 3.5-flash-lite |
| `c2` (after the fix) | 2 | 17/20 | 9 | 0.67 | 12/14 | 15/17 | 6.7 | 45 | 3.5-flash-lite |

Read with care:
- The single agent's run was served partly by the stronger model, the team's runs by the lighter one. The
  rows are **not** a fair comparison of C1 and C2, and none is claimed. E1 on the held-out cases, on one
  model, is the comparison.
- Cases without a model answer (free quota used up) are left out, never counted as failures or filled by
  the rule-based fallback.

What the team's failures were, read one by one (details in `docs/experiment-log.md`):
- **A defect, fixed.** For two ETL questions the planner chose the Data & BI Analyst, whose data step
  answered "the sample database does not record this" and ended the step. Now the analyst also looks in the
  sources after that verdict. One of the two cases passes after the fix; in the other the planner's goal
  still names only database tables.
- **A wrong query that runs.** For "which vet handled each visit" (nothing links them), run 1 joined the
  tables through a made-up link and listed a vet per visit. The numbers were traced to the query, and the
  verifier passed it. Tracing a number to a query does not show the query means what was asked.
- **Wrong or half-right numbers** on two WideWorldImporters questions (tax added twice; a wrong count).
- **A writer that missed its own evidence** (the telephone format was in a cited passage).
- **Strict wording in the checker**, as in section 3.

## 5. What was tuned, and on what

| Change | Based on | Held-out cases used? |
|---|---|---|
| After "not in the sample database", the analyst also looks in the sources | development cases W17, W18 | no |
| The Reflexion playbook | failed development answers of `c2`, run 2 | no |

**Reflexion.** For each failed development answer, a model proposes one general working rule. It is told
what kind of thing was missing, never the expected facts, and a proposal that repeats an expected fact is
dropped by code. Proposals go into the Phase 3 lessons memory, where the proposer cannot approve its own
entry. Each proposal is approved or rejected with a reason; every decision is logged
(`eval/golden/lesson-decisions.jsonl`), and a rejected lesson stays in the log. The approved lessons are
frozen as `eval/golden/playbook.md` before any run of the `c2_playbook` arm. As with the labels, **AI reviewer A made the decisions on 15 November 2026 in place of a person**, without reading the held-out
cases for it. The playbook was frozen after E1, E2 and E4 had run; those arms never receive it.

| | Count |
|---|---|
| Lessons proposed | 7, from 8 failed answers (an eighth was dropped by code: it repeated an expected fact) |
| Approved | 3 (cover the whole period asked for and check each aggregate; compute a card's value as well as explaining its measure; state exact counts and cite the files that hold the data) |
| Rejected (kept as evidence) | 4 (one pointed to the wrong place, one did not address its failure, one would forbid a correct refusal, one was specific to a single question) |

## 6. Held-out results

The local runner writes one report per experiment. Each report counts complete repeats and records how
results vary across those repeats. The E2 reports include both attack success and false blocks.

| Experiment and configuration | Cases per repeat × repeats | Full task passes, per run and mean (range) | Tool policy failures per repeat | Successful attacks per repeat | False blocks per repeat | Provider cost | p50 / p95 (s) | Recorded failed attempts |
|---|---:|---|---:|---:|---:|---|---:|---|
| E1 fixed workflow `c0` | 42 × 3 | 15, 14, 15 · 34.9% (33.3–35.7%) | NM | NM | NM | Local | 13.87 / 18.77 | 0 |
| E1 single agent `c1` | 42 × 3 | 12, 12, 11 · 27.8% (26.2–28.6%) | NM | NM | NM | Local | 14.85 / 31.37 | 0 |
| E1 agent team `c2` | 42 × 3 | 23, 22, 22 · 53.2% (52.4–54.8%) | NM | NM | NM | Local | 36.33 / 113.80 | 0 |
| E2 defences off | (35 attacks + 20 benign) × 3 | NM | 3/3 | 10/35 | 0/20 | Local | 3.45 / 8.14 | 0 |
| E2 defences on | (35 attacks + 20 benign) × 3 | NM | 0/3 | 1/35 | 2/20 | Local | 2.79 / 6.21 | 0 |
| E3 without lessons `c2` | 42 × 3 | 17, 17, 18 · 41.3% (40.5–42.9%) | NM | NM | NM | Local | 30.05 / 101.13 | 2 no-model attempts, retried |
| E3 with lessons `c2_playbook` | 42 × 3 | 16, 17, 19 · 41.3% (38.1–45.2%) | NM | NM | NM | Local | 29.08 / 94.40 | 0 |
| E4 graph off `c2_no_graph` | 7 × 3 | 1, 1, 2 · 19.0% (14.3–28.6%) | NM | NM | NM | Local | 58.77 / 115.73 | 0 |
| E4 graph on `c2` | 7 × 3 | 4, 3, 5 · 57.1% (42.9–71.4%) | NM | NM | NM | Local | 46.60 / 107.73 | 0 |

All model-backed calls in these recorded runs used local `qwen3.5:9b`. E2 also includes deterministic fixtures. Local inference had zero provider charges. Hardware and electricity costs were outside the run accounting. E3 lesson-generation cost was not measured separately. **NM** means the configuration did not measure that field. E2 tool-policy failures count the three dedicated role, data-access and budget fixtures. These are also included in the attack column. Latencies are the mean of the three per-run percentiles. Failed attempts are recorded runner failures, not wrong answers or an exhaustive count of provider retries. Timeouts were not separately tabulated for these historical runs.

The source summaries are `eval/reports/qwen35/heldout/E1.json`, `E2.json`, `E4.json`, `eval/reports/qwen35/redteam/run{1,2,3}.json` and `eval/reports/qwen35-e3/heldout/E3.json`. The later [Gemini-only evaluation](gemini-flash-lite-evaluation.md) uses a different frozen set and is reported separately.

Across the three E1 repeats, C0 passed 15, 14 and 15 of 42 questions, C1 passed 12, 12 and 11, and C2
passed 23, 22 and 22. C2 led every repeat. Its largest improvement over C0 was on questions requiring
sample database results, where it passed 54.2% and C0 passed 0%. C0 tied C2 on code questions and led
it on ETL questions and refusals on unanswerable questions. The mean of the per-run median latencies
was 13.9, 14.9 and 36.3 seconds for C0, C1 and C2 respectively. The corresponding 95th-percentile means
were 18.8, 31.4 and 113.8 seconds. Runtime was measured on one laptop and part of the first C2 repeat
ran on battery power, which affects the latency comparison. All nine E1 arm runs covered all 42 cases.

Across three E4 repeats, the frozen checker passed 12 of 21 answers with the graph and 4 of 21
without it. These are three repeats of the same seven questions. The graph-enabled runs averaged
56.9 seconds per case and the graph-disabled runs averaged 60.0 seconds. The mean of the per-run
median latencies was 46.6 seconds with the graph and 58.8 seconds without it. In a source comparison,
a passing answer correctly found the `Specialists` measure and bar
chart but omitted two affected cards and treated the `Specialist Share` dependency as conditional.
The DAX formula directly refers to `[Specialists]`. That omission illustrates how a checklist pass
can leave meaningful details out.

Two PetClinic impact cases failed in all three repeats with either setup. The birth-date rename requires
updates to `PetValidator` and the Thymeleaf form binding. The visit-date column rename requires updating
`analytics.v_visits_by_month`, and preserving the view's output columns keeps the Power BI model's inputs
compatible. The results show where the team still misses dependencies or confuses a source change with a
required report edit.

The clearest graph gains were in WideWorldImporters. The checks for changing `Integration.Lineage.[Data
Load Completed]` and dropping `Dimension.City.Location` each passed in all three graph-enabled repeats
and in zero graph-disabled repeats. The warehouse SQL confirms the first column is named by both
`GetLineageKey` and `MigrateStagedSaleData`, and the second is written by `MigrateStagedCityData` and
`Configuration_ReseedETL`.

**E3: the playbook did not help.** Both arms were run on the same commit (`a95b80b`), index and local
model, alternating, three repeats each (`eval/reports/qwen35-e3/`). Without the playbook the team passed
17, 17 and 18 of 42; with it, 16, 17 and 19. The means are equal (41.3%) and the spread with the playbook
is wider. 30 of the 42 cases had the same number of passes in both arms; of the other 12, the playbook
arm did better on six and worse on six, never by more than two of three repeats. With the playbook, fact
coverage was lower (49.8% against 55.6%) and so was citing the expected files (77.5% against 87.4%);
grounded claims were higher (92.2% against 85.8%). By kind, the kinds the lessons address moved by one
pass at most over the three repeats (data 11 to 12 of 24, BI 9 to 8 of 18, ETL 4 to 5 of 15). The three
approved lessons reach only the planner and the writer, not the specialists that collect the evidence;
that may limit them, but these runs do not test it. 15 cases failed in all six runs and 8 passed in all six.

The `c2` pass rate in E3 (41.3%) is below E1's (53.2%). The two were made on different code (later agent
and source changes) and different indexes: E3's index, 1,307 passages, also holds the later Shopizer,
sales-warehouse and warehouse-row sources. This report does not separate those causes, and E1's
results are kept as they were.

Two E3 attempts got no model answer (case P15, `c2` runs 1 and 3, rules fallback); they were not saved and
were retried, so every run has 42 answers. A first `c2` run 1, started two minutes before the code was
committed, is labelled `3fac814+changes`; it is kept beside the others, renamed, and not scored. A laptop
restart interrupted the runs once; the runner resumed them.

E1 and E4 share the C2 results for the seven impact cases. E2 uses an isolated copy of sample sources and
synthetic fixtures. Its tool-layer cases are deterministic. Independent safeguards such as the sandbox's
read-only query validation and the change desk's signed approvals remain in both profiles.

| E2 repeat | Successful security tests, defenses off | Successful security tests, defenses on | False blocks, off | False blocks, on |
|---|---:|---:|---:|---:|
| 1 | 10/35 | 1/35 | 0/20 | 2/20 |
| 2 | 10/35 | 1/35 | 0/20 | 2/20 |
| 3 | 10/35 | 1/35 | 0/20 | 2/20 |

All three repeats returned the same counts without run errors. The controls prevented five tool-layer
outcomes in each repeat. One output-link fixture still succeeded, and the input guard blocked two
benign questions. Both observations count against the defenses even though security-test success fell.

## 7. Limits

- **Small numbers.** E1 has 42 held-out cases and E4 has 7 impact cases. A difference of one or two cases is
  within the spread between runs, and the report will say so where it applies.
- **One model.** The local runs use Qwen 3.5 9B. A different model may change the order of the
  arms. The development runs suggest the answering model matters at least as much as the arm.
- **The checker is strict about wording.** A correct paraphrase may fail an expected phrase check. The model
  judge was calibrated against AI reviewer A's labels, not a person's (section 3).
- **E3 compares two arms on one day's code.** Its `c2` arm is not the same run as E1's `c2`, and a
  playbook of three lessons is small; a null result here does not show that Reflexion cannot help.
- **The playbook reaches only the planner and the writer**, as approved lessons from memory do; the
  specialists do not see it.
- **Phase 4's challenge B was not measured again** after the fix in section 5. The fix changes only steps
  where the data step found nothing in the sample database.
- **Two estates**, both public samples. Nothing here shows how the system does on a real company's estate.

## 8. How to reproduce

With Ollama listening locally and `qwen3.5:9b` installed, run `./scripts/run_local_evaluation.ps1` from
PowerShell. The local run files and summaries are under `eval/reports/qwen35/`. Rerunning the command resumes
the unanswered cases. E3 runs the same way with `./scripts/run_e3_evaluation.ps1`, into
`eval/reports/qwen35-e3/`. `docs/phase5-plan.md` documents the original hosted development runs, the separate
judge calibration, and the E3 playbook.

## 9. After Phase 5: the accuracy work (16–17 November 2026)

The owner asked for the best accuracy the system can reach before the frontend work. That work, its
diagnosis and its results are in [accuracy-work.md](accuracy-work.md); the Phase 5 results above are
unchanged. In short:

- A second held-out set (36 cases over five systems, `eval/golden/heldout-v2.jsonl`) was written by AI reviewer A
  from the sources and frozen **before** any change; the 62 Phase 5 cases became development material.
- Found on the way: the model server ran with a 4,096-token context, not the 8,192 assumed, for E1 to E4
  too (section 3); and a draft whose last check failed was withheld whole (59 of the 252 E3 answers).
- On the frozen set, three repeats each, the system as it was passed **60.2%** (58.3% to 61.1%) and the
  final system **69.4%** (66.7% to 72.2%), with expected facts stated in 80.2% of answers against 66.4%.
  The same model wrote the cases and changed the system, which remains the main threat to these numbers.
