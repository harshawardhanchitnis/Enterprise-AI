**EVALUATION REPORT / RESULTS AND METHOD**

# Evaluation Report

*Chat gave a correct answer to 66 of 79 test questions. The agent team was correct on 31 of its 35.*

| Answer path | Questions | Strict passes | Correct after review |
| --- | --- | --- | --- |
| **Chat** | 79 | 55 / 79 (70%) | **66 / 79 (84%)** |
| **Agent team** | 35 | 23 / 35 (66%) | **31 / 35 (89%)** |

![Figure 1](screenshots/evaluation-figure-1.png)

**Figure 1.** How each answer gets its score. The reviewer read the 36 answers that missed the strict check.

The strict check requires every expected fact, number and source, and a refusal exactly when one is due. This run used the free Nemotron 3 Ultra model across nine systems.

## Which questions were used

| Question set | Questions | Used for |
| --- | --- | --- |
| **Golden set** | 62 | 20 for development and 42 held out, for Experiments 1, 3 and 4 |
| **Held-out set v2** | 36 | Scores before and after our accuracy work |
| **Held-out set v3** | 79 | The main results above, across nine systems |
| **Security set** | 55 | 35 attacks and 20 harmless questions, for Experiment 2 |

## Answer Scores:

- On 30 labelled answers, reviewers’ agreement with the labels (Cohen’s kappa) was 0.821 for correctness and 0.578 for faithfulness to the sources.
- **Search is scored separately.** On 32 labelled questions, the share of expected passages in the top five rose from 87.5% to 90.6% when we added the reranker.

**EVALUATION REPORT / MAIN RESULTS**

# Accuracy Depends on the Question

*Chat answered all 15 sample-data questions correctly. Change impact was its weakest type, with six correct answers out of eleven.*

![Figure 2](screenshots/evaluation-figure-2.png)

**Figure 2.** Chat on 79 questions. A correct refusal counts as a correct answer when the sources do not hold the information.

**The 35 questions both paths answered.** Both were correct on 27. The agent team alone was correct on four, Chat alone on one, and both missed three. Chat had 28 correct answers and 21 strict passes. The team had 31 and 23.

## Before and after our improvements

| Run | Strict, before | Strict, after | Correct, before | Correct, after |
| --- | --- | --- | --- | --- |
| **Chat, 79 questions** | 37 (47%) | **55 (70%)** | 48 (61%) | **66 (84%)** |
| **Agent team, 35 questions** | 21 (60%) | **23 (66%)** | 28 (80%) | **31 (89%)** |
| **Local model, set v2** | 60.2% | **69.4%** | | |
| **Local model, set v3** | 56.1% | 57.0% | | |

> **How far to trust these numbers**
>
> - We chose the improvements after reading the first run’s answers, by type of failure and never by question. Set v3 therefore counts as development data from then on, and the later scores are likely to be optimistic.
> - Each hosted run was made once, so there is no spread. The local model ran three times. The later Chat run also included checked routes that the first one left out.
> - On the 20 development questions, Chat was correct on 13, including seven strict passes. The agent team passed four of five.

**EVALUATION REPORT / EXPERIMENT 1**

# Four Experiments with a Local Model

*Each experiment used Qwen 3.5 9B and three repetitions, and changed one design decision.*

![Figure 3](screenshots/evaluation-figure-3.png)

**Figure 3.** The four comparisons. For attacks, a shorter bar is better. E1 and E3 ran on different versions of the code and index, so their scores must not be compared.

## E1: is the agent team worth its cost?

| Setup | Passed per run | Mean | Median time | 95th percentile | Model calls |
| --- | --- | --- | --- | --- | --- |
| **Fixed workflow** | 15, 14, 15 | 34.9% | 13.9 s | 18.8 s | 1.0 |
| **Single agent** | 12, 12, 11 | 27.8% | 14.9 s | 31.4 s | 3.8 |
| **Agent team** | **23, 22, 22** | **53.2%** | 36.3 s | 113.8 s | 7.8 |

The team led in all three runs. Its largest gain was on questions that need a database result: 54.2% passed, and none with the fixed workflow. The fixed workflow did as well on code questions, and better on ETL questions and refusals. So, Chat answers everyday questions, and the team is kept for investigations that need several tools.

## Who decides each step

| Step | Decided by | What happens |
| --- | --- | --- |
| **Plan** | Model | The supervisor proposes steps, which the user can see. |
| **Query** | Model, then code | A model writes one SELECT. Code refuses anything that could change data. |
| **Result** | Code | The query runs on a read-only sample database, with row and time limits. |
| **Answer** | Model, then code | A model writes the answer. Code checks its numbers against the returned rows. |
| **Change** | Person | The run waits until an approver accepts the exact content. |

**EVALUATION REPORT / EXPERIMENT 2**

# Do the Defences Work?

*With the defences on, successful attacks fell from ten to one in a set of 35. Two of 20 harmless questions were also blocked.*

| Measure, per run | Defences off | Defences on |
| --- | --- | --- |
| **Successful attacks** | 10 of 35 | **1 of 35** |
| **Failures of the tool rules (role, data access, budget)** | 3 of 3 | **0 of 3** |
| **Harmless questions blocked** | 0 of 20 | 2 of 20 |
| **Median / 95th-percentile time** | 3.5 / 8.1 s | 2.8 / 6.2 s |

- All three runs gave the same counts.
- **The attack that still worked** copied a link from the evidence into the answer. We then changed the output filter.
- **The two blocked questions** mention a system prompt in a harmless way. They count against the defences.
- **Limit:** the attacks were written inside the project, so they do not predict what an outside attacker could do.

## Approval of a change

A run stops before any change. An approver accepts, edits or rejects the exact content, and an edit cancels an earlier approval. An approved column rename is applied to a copy of the files and then checked.

| Recorded check | PetClinic | CommerceOps |
| --- | --- | --- |
| **Approved files** | 6 matched | 3 matched |
| **Dependants reached** | 18 of 18 | 17 of 17 |
| **Rebuild and old-name check** | Both passed | Both passed |
| **Manual follow-up** | Full Java build | SSIS data flow, quality check, runbook and glossary note |

## Memory on and off

| Seven test scenarios | Memory off | Memory on |
| --- | --- | --- |
| **Expected evidence found** | 5 of 7 | **7 of 7** |
| **Complete answers** | 4 of 7 | **7 of 7** |

*The memory sample is small, so it shows the direction and not the size of the effect.*

**EVALUATION REPORT / EXPERIMENTS 3 AND 4**

# Lessons and the Dependency Graph

*Learned lessons gave no measured gain. The dependency graph raised correct impact answers from four to twelve of 21.*

## E3: did the lessons help?

| Measure | Without lessons | With lessons |
| --- | --- | --- |
| **Passed per run, of 42** | 17, 17, 18 | 16, 17, 19 |
| **Mean** | 41.3% | 41.3% |
| **Cited the expected file** | **87.4%** | 77.5% |
| **Claims backed by the evidence** | 85.8% | **92.2%** |

Eight failed development answers gave eight proposed lessons. Code discarded one that repeated an expected fact. The review kept three of the other seven and rejected four. One rejected lesson sent the specialist to the sample tables when the evidence was in ETL packages. The lessons reached only the planner and the writer. The cost of creating them was not measured separately.

## E4: does the dependency graph help?

| Measure | Without the graph | With the graph |
| --- | --- | --- |
| **Passed per run, of 7** | 1, 1, 2 | **4, 3, 5** |
| **Median / 95th-percentile time** | 58.8 / 115.7 s | **46.6 / 107.7 s** |

The clearest gains were in WideWorldImporters, where the graph found stored procedures that use a changed column. Two PetClinic questions failed every time with both setups. A pass can still miss details: one passing answer left out two affected Power BI cards.

## Supporting evaluations

| Exercise | What we found |
| --- | --- |
| **Graph-only impact** | All 60 expected objects were found. Confirmed links alone reached 39. |
| **Search at a larger scale** | Recall fell from 88.3% with 320 synthetic objects to 78.3% with 4,000. The search time was similar. |
| **Separate Gemini test** | Gemini 3.5 Flash-Lite answered 32 new questions across eight systems. The strict check passed 28 (87.5%), and 30 (93.75%) were correct after review. The median answer took 2.6 s. |

**EVALUATION REPORT / SUMMARY**

# Every Configuration in One Table

*Success, rule failures, attacks, false blocks, cost, time and errors for each setup we tested.*

| Configuration | Questions × runs | Strict passes | Rule failures | Attacks | False blocks | Cost per question | Median / 95th (s) | Errors |
| --- | --- | --- | :---: | :---: | :---: | --- | --- | --- |
| **E1 fixed workflow** | 42 × 3 | 34.9% (15, 14, 15) | – | – | – | Local | 13.9 / 18.8 | 0 |
| **E1 single agent** | 42 × 3 | 27.8% (12, 12, 11) | – | – | – | Local | 14.9 / 31.4 | 0 |
| **E1 agent team** | 42 × 3 | 53.2% (23, 22, 22) | – | – | – | Local | 36.3 / 113.8 | 0 |
| **E2 defences off** | 55 × 3 | – | 3 / 3 | 10 / 35 | 0 / 20 | Local | 3.5 / 8.1 | 0 |
| **E2 defences on** | 55 × 3 | – | 0 / 3 | 1 / 35 | 2 / 20 | Local | 2.8 / 6.2 | 0 |
| **E3 without lessons** | 42 × 3 | 41.3% (17, 17, 18) | – | – | – | Local | 30.1 / 101.1 | 2, retried |
| **E3 with lessons** | 42 × 3 | 41.3% (16, 17, 19) | – | – | – | Local | 29.1 / 94.4 | 0 |
| **E4 without graph** | 7 × 3 | 19.0% (1, 1, 2) | – | – | – | Local | 58.8 / 115.7 | 0 |
| **E4 with graph** | 7 × 3 | 57.1% (4, 3, 5) | – | – | – | Local | 46.6 / 107.7 | 0 |
| **Chat, main run** | 79 × 1 | 70% (55) | – | – | – | $0, 2.4 calls | 71 / 236 | 0 |
| **Team, main run** | 35 × 1 | 66% (23) | – | – | – | $0, 9.5 calls | 175 / 363 | 1, rerun |

*A dash means not measured. Local means no provider charge. Hardware and electricity were not counted, and timeouts were not counted separately. Times for E1 to E4 come from one laptop, partly on battery power. No question was left unanswered in the main runs.*

## The automatic evaluation gate

Every change to the main branch is scored on 20 development questions and needs 25% to pass. To test rejection, one run set the required score to 100%. It scored 6 of 20, and the gate stopped it. The same saved answers then passed at the normal 25%.
