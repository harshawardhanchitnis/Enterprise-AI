# Held-out set v3

`eval/golden/heldout-v3.jsonl` contains **79 cases over nine systems**. The questions, reference
answers and scoring checks were frozen on 23 November 2026 before any accuracy changes were tuned
on them.

**Current SHA-256** (line endings normalised by `eai.eval.golden.file_hash`):
`b647e405b6f26ffa4a1314e55a82d7879c75868a44cb8e1914783fbd7282d883`

The writer labels in the `author` field were renamed on 30 November 2026 to `writer-a`, `writer-b`
and `reviewer-a`. The latest metadata edit updates the wording of case `C01`'s `review_note`.
The [previous file snapshot](https://github.com/harshawardhanchitnis/Enterprise-AI/blob/c63cf69bae6b78906bc29943c72d795c30c56591/eval/golden/heldout-v3.jsonl)
has SHA-256 `ad36f39be7f6ca58bc078fbd72567965dc72f1067e73b542eebd4df5938c88a1`.

Every scored run records the fingerprint of the file it used in `cases_sha256`. Use that value
to identify the snapshot for a recorded run.

## Who wrote it

| Writer | Cases | Systems |
|---|---|---|
| Writer A, (`writer-a`) | A01–A40, 39 kept | Cedarline 14, PetClinic 10, Shopizer 8, Dagster 7 |
| Writer B, (`writer-b`) | B01–B40, 39 kept | WideWorldImporters 13, sales warehouse 10, CommerceOps 8, dbt-codegen 4, WWI wiki 4 |
| Reviewer A (`reviewer-a`) | C01 | Dagster 1 (replaces A37) |

Kinds: bi 12, data 15, etl 14, impact 11, code 12, api 5, unanswerable 10.

## How it was written

- Both writers worked from the same brief, at the same time and independently.
- They worked in a copy of the project that held the **datasets only**: the source projects, the sample
  databases, `Sample Data/`, `demo-estate/`, `config/settings.yaml`, the existing question sets and the checker.
  It had no assistant code, prompts, tests, documentation, past answers, scores, keys or user data.
- They could not and did not run the assistant. Questions came from the source files, and every data answer
  from a read-only query on the sample database.
- Each handed in a JSONL file and a report with its working for every case.

## How Reviewer A reviewed it

- **Form.** `scripts/check_cases.py` checks fields, IDs, systems, file paths and repeats of earlier sets.
  Both files passed.
- **Rules.** Neither writer changed any file outside its output folder.
- **Searchable sources.** Every `must_cite` file is among the files indexed for its system.
- **Data answers.** All 16 data answers were re-run on the sample databases and matched exactly: writer A 7 of 7,
  writer B 9 of 9.
- **Source spot-checks.** A sample of code, API, ETL and documentation answer keys was read in the source, and
  all were correct:
  - Writer A: 7 of 7, including `LinkedHashSet` visits, the `Vets` wrapper, the pet-type name limits of 1 to 80,
    `201 Created` for order history, the shipping and handling sort orders, `Validate.notEmpty` and
    `materialized: table`.
  - Writer B: 5 of 5, including `UNION ALL` of customer and supplier transactions, `MaxAgeHours = 24`,
    `PF_Date`/`PS_Date`/`SCHEMA_ONLY` and `ISNULL(prd_cost, 0)`.
  - The Power BI visual details that writer B's BI questions need are present in the search index.
- **Edits.** These are listed below and were applied to the writers' files as handed in. Before the set was
  frozen, three things were checked: every case passes the validator,
  every data answer still reproduces, and every changed check still accepts the writer's own reference answer.

| Case | Change | Why |
|---|---|---|
| A20, A22, A25, A26, A27, A30, A34, B17, B28, B29, B35 | stronger `must_mention` items | a bare word such as `GET`, `POST`, `true`, `null`, `table`, `card` or `country` passes almost any answer |
| B04, B05, B06 | question reworded | the question quoted column names or a SQL filter; asked as a person would |
| B07 | dropped | in plain words it is ambiguous (the documentation and the data disagree on which order `BackorderOrderID` points to); in SQL terms it tests nothing a person would ask |
| B16, B18 | question trimmed | a minor slicer or exclusion detail would fail an otherwise right answer |
| A37 | dropped, replaced by C01 | it tested a pitfall that the estate's own guide already explains |

B21 and B31 also have several parts. They were kept as written, because an impact or run-order question
needs those parts to be right.

## Findings the writers reported about the estate

These are left for the accuracy work and the estate guides. They are not fixed here.

- WideWorldImporters: the date dimension in the sample database uses a November fiscal year, but
  `GenerateDateDimensionColumns.sql` computes a July one. B02 uses the database.
- WideWorldImporters: the `Orders.BackorderOrderID` column description contradicts how the data-load
  procedure and the rows use it.
- Sales warehouse: the README's run order disagrees with the precedence links in the SSIS orchestrator packages
  (B21).
- Dagster: `schema.yml` calls `orders_cleaned.date` a timestamp, but the SQL returns the day of the month (A35).
- Gemini's report lists ten such contradictions in all, in section 5.

## Rules for using it

1. Run it once on the current system **before** changing anything, to get the baseline:
   `EAI_GOLDEN_CASES=eval/golden/heldout-v3.jsonl eai golden run --arm c2 --split heldout --run 1 --final`
   (three runs, as for v2).
2. Use failures in general terms only. Never write a fix that names a case, its question or its expected answer.
3. Never edit this file. If a case turns out to be wrong, record it here and score it as it stands, as v2 did.
4. Do not add these cases to the development set. Thumbs-down feedback (`eai feedback export`) and new
   questions go into a new set.
