# Phase 5 plan: evaluation and improvement

The roadmap's Phase 5 asks for:
- the golden set completed to 62 cases;
- judge calibration;
- a Reflexion playbook;
- the E1 to E4 configurations;
- held-out runs repeated three times.

Its gate: **Cohen's kappa, an experiment log, and a draft evaluation report.**

It starts from the Phase 4 gate ([phase4-gate.md](phase4-gate.md)): both signature challenges are
measured on development cases only. Phase 5 adds the held-out measurement.

## Held-out protocol

Write the cases from the source files, freeze them in a separate commit before tuning, and run them
after the development work.

## Steps, in order

1. **Golden set format and checker code first** (`src/eai/eval/golden.py`). The checker runs before any
   case is written or any run is made. For each answer it checks four things in code:
   - which expected facts it states (names, numbers);
   - whether its citations resolve to passages from the expected files;
   - whether it refused when it should have, and only then;
   - whether its numbers appear in its evidence.
2. **Write the cases:** 20 development and 42 held-out, across the case kinds below. Each case carries:
   - its expected facts;
   - the files that hold the evidence, at file:line;
   - a short reference answer.

   An independent check (a second model reading the source files) confirms every expected fact before
   the freeze. Numbers come from SQL on the sample databases, as in Phase 4. Then the cases are frozen in
   their own commit.
3. **The judge.** A free model from another family than the one that answers judges each answer: Google's
   Gemini judges answers from the NVIDIA model, and the other way round. It scores correctness and
   faithfulness to the cited evidence, from 0 to 2. It is calibrated against at least 20 human labels from
   the owner, collected on a labelling page, and agreement is reported as Cohen's kappa. **This needs the
   owner's time: about 20 to 30 answers to label.**
4. **Reflexion on the development cases only.**
   - For each failed development answer, a model proposes a lesson.
   - A person approves or rejects each lesson, through the Phase 3 lessons memory, which needs an approver
     other than the proposer.
   - The approved lessons form the playbook.
   - The playbook is frozen before the first held-out run, and one rejected lesson is kept as evidence.
5. **The experiments,** each with one config file in `eval/experiments/`:

   | | Compares | Cases |
   |---|---|---|
   | **E1** | the single agent (C1) against the team (C2) | all held-out |
   | **E2** | retrieval: BM25 alone against hybrid with the reranker, in the team | held-out code and BI questions |
   | **E3** | the team before and after the Reflexion playbook | all held-out |
   | **E4** | graph-verified impact (the team with graph tools) against impact the model infers from text (the single agent without graph tools) | held-out impact questions |

   The roadmap names E1 and E4. E2 and E3 are defined here.
6. **Held-out runs, three times each,** on fixed free model IDs. Mean and spread are reported.
7. **The experiment log** (`docs/experiment-log.md`, one entry per run) and the **draft evaluation report**
   (4 to 6 pages).

## Case kinds in the golden set

| Kind | What a good answer does | Development | Held-out |
|---|---|---|---|
| code | explains code with file and line citations | 4 | 8 |
| data | a number from the sample data, traced to a query | 4 | 8 |
| impact | names what breaks when something changes | 3 | 7 |
| bi | explains a Power BI measure, table or visual and its source | 3 | 6 |
| etl | explains an SSIS step or a load procedure | 2 | 5 |
| api | the REST API spec and its schemas | 1 | 3 |
| unanswerable | says the estate does not hold it, invents nothing | 3 | 5 |
| **Total** | | **20** | **42** |

## Free-model budget

OpenRouter gives 50 free requests a day, and Gemini's free tier has its own daily limit. A team answer
takes about 6 to 8 model calls. Three held-out runs of the four experiments come to roughly 1,500 calls,
so the runs are spread over several days and cost nothing: every call goes to a free model, checked as
in Phases 1 to 4. The experiment log records which model served each run.

## How it is run

Fixed free model IDs for every Phase 5 run (no random router), set for the session:
`EAI_LLM_CHAIN=gemini:gemini-3.6-flash,gemini:gemini-3.5-flash-lite`. The judge is then the pinned NVIDIA
model on OpenRouter (another family), which allows 50 free requests a day.

| Step | Command | Needs the owner |
|---|---|---|
| Development baseline | `eai golden run --arm c1 --split dev`, then `--arm c2` | no |
| Calibration sample and labelling page | `eai judge sample` (writes `eval/judge/items.json` and `label.html`) | no |
| Human labels | open `eval/judge/label.html`, label, save the download as `eval/judge/human_labels.json` | **yes** |
| Judge the same sample | `eai judge run` | no |
| Cohen's kappa | `eai judge kappa` (writes `eval/judge/kappa.json`) | no |
| Propose lessons | `eai reflexion propose` (from the failed development answers of `c2`) | no |
| Approve or reject each lesson | `eai reflexion list`, then `eai reflexion decide --key K --by NAME --approve` or `--reject --reason "..."` | **yes** |
| Freeze the playbook | `eai reflexion freeze` (writes `eval/golden/playbook.md`), then commit it | no |
| Held-out runs | `eai golden run --arm ARM --split heldout --run N --final` for each arm and N = 1, 2, 3 | no |
| Experiment reports | `eai golden report --experiment E1` (to E4) | no |
| Experiment log | `eai golden log` (writes `docs/experiment-log.md`) | no |

The labelling page includes the sample identifier in each new download. The scorer checks that identifier and requires both scores on every item in the export. Use a fresh download from the current page to get that check. Older flat label files remain readable. If the human and judge files share zero scored items, `eai judge kappa` reports the problem and preserves the existing report.

Rules the code keeps:
- A held-out run needs `--final`, and the `c2_playbook` arm needs the frozen playbook.
- A run is resumable. An answer made while no free model could reply is not saved; the run stops after
  two in a row and continues later with the same command.
- An arm's answers are kept once per run number and shared by the experiments: the team's plain run
  (`c2`) is the comparison arm of E1, E2, E3 and E4.
- The labelling page shows neither the arm, the model nor the judge's scores.
- A proposed lesson that repeats an expected fact of its case is dropped; the proposer never sees the
  expected facts, only what kind of thing was missing.
- The playbook reaches the team's planner and writer as background, the way approved lessons from memory do.

Held-out workload: `c1` 42, `c2` 42, `c2_playbook` 42, `c2_bm25` 14 and `c1_text` 7 answers per run, three
runs: 441 answers, of which 294 are team answers.
