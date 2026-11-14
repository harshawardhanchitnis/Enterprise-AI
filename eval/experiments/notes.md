## Notes, by date

### 14 November 2026: development baseline (run 1) and one fix

- **Models.** The runs used the chain `gemini:gemini-3.6-flash, gemini:gemini-3.5-flash-lite`. When the first
  model's free quota for the day is used up, the second answers; the "served by" column shows which. The
  team's run 1 was answered by `gemini-3.5-flash-lite` alone, the single agent's run 1 partly by
  `gemini-3.6-flash`. **So the two development runs are not a like-for-like comparison**, and no conclusion
  about C1 against C2 is drawn from them. Case W24 got no model answer in the team's run 1 (quota) and is not
  in the file: 19 of 20.
- **Decision for the held-out runs:** one model only, `EAI_LLM_CHAIN=gemini:gemini-3.5-flash-lite`, for every
  arm and run, so that the arms differ in nothing but what the experiment changes.
- **Result.** The single agent passed 12 of 20, the team 7 of 19.
- **What the team's failures were** (read one by one):
  - *W17, W18 (ETL):* the planner gave the question to the Data & BI Analyst, whose verified data step
    answered "the sample database does not record this" and stopped there. The question was about the SSIS
    package, not the data. This is a defect in the Phase 4 data step, not a model slip.
  - *W02 (data):* the data step refused a question the data answers (the lighter model said the catalog
    shows no columns).
  - *P32 (unanswerable):* the data step joined visits to vets through a made-up link and listed a vet per
    visit. The query ran, so the numbers were "traced"; the verifier passed it.
  - *W01, P23 (data):* a wrong number (tax added on top of a price that already includes it) and a missing
    one (the card's value was described, not computed).
  - *P01 (code):* the writer said the evidence did not hold the answer although passage S9 did; the
    verifier objected, and the one allowed revision did not fix it.
  - *P02, P17, P18, P27, P28:* partly a strict checker (P02 says "a page attribute of 1" where the checker
    wants "page 1"), partly facts really left out. The judge scores exist for this reason.
- **Fix made (code, development cases only):** when the verified data step says the sample database does
  not hold the answer, the analyst now also looks in the sources with its usual tools, and is told what the
  data step found (`src/eai/agents/specialists.py`, `work_step`). Before, that verdict ended the step.
  The team's development run 2 measures the fix. The held-out cases were not run or read for it.
- **Not fixed, on purpose:** P32, W01 and P23 are left to the Reflexion playbook (experiment E3), so that E3
  measures something. The frozen checker is not changed.

### 14 November 2026: development run 2 of the team (after the fix), judge set up

- **Run 2** answered 17 of 20 (three cases got no model answer: quota) and passed 9, all on
  `gemini-3.5-flash-lite`. W17 now passes: the analyst read the SSIS package after the data step found
  nothing. W18 still fails: the planner's goal for the step named only database tables, and the analyst
  followed it. W02 no longer refuses, but it is half right: the tax total is
  correct and the invoice count is wrong (65,941 where the data gives 20,303). P32 now refuses correctly
  ("does not associate a vet with each visit"), in words the frozen checker's refusal list does not hold.
  That is a checker limit, left as it is and shown by the judge.
- **Judge.** The NVIDIA model used all 2,048 output tokens on hidden reasoning and returned nothing; with
  8,000 it answers. Its first score: P02 (failed by the checker for wording) gets correctness 2.
- **Reflexion.** From run 2's 8 failed answers a model proposed 8 lessons; code dropped one (P28) because it
  repeated an expected fact of its case. The other 7 wait for the owner's decision (`eai reflexion list`).
- **Judge on the calibration sample.** All 30 sampled development answers are judged
  (`eval/judge/judge_labels.json`). The owner's labels are still missing, so there is no kappa yet.
