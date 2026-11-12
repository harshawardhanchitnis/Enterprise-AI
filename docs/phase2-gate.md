# Phase 2 gate record

The roadmap's Phase 2 gate asks for three things: the workflow's graph diagram, a kill-and-resume demo,
and a replan trace. All three are below, each from a real run on 9 November 2026 with free models only
(OpenRouter's `nvidia/nemotron-3-ultra-550b-a55b:free` unless stated otherwise).

## 1. The workflow graph

Generated from the compiled LangGraph by `eai agent-graph`: [agent-graph.md](agent-graph.md). Solid edges
always run; dotted edges are the conditional routes (which specialist runs next, when to replan, when to
revise, when the Action agent drafts a ticket).

```
plan ─► specialist ─► check ─┬─► next specialist ...
 (supervisor)  (code / data / │   (graph vs database)
                impact)       └─► replan ─► specialist ...   (when the tools disagree; at most 2)
... ─► synthesize ─► verify ─┬─► synthesize   (revise once, with the verifier's problems)
                             ├─► action       (draft a change ticket, if asked and allowed)
                             └─► finish
```

## 2. Kill and resume

Every node's result is saved before the next node starts (LangGraph checkpoints, `durability="sync"`;
SQLite locally, PostgreSQL in Docker). A run is resumed by its thread ID, and finished nodes, with their
tool and model calls, are not run again.

**A real crash, resumed (live model).** Thread `live-a01`, "If I rename owners.telephone, what breaks
across SQL, code and Power BI, and how many owners have a telephone on file?". After the answer was
written (the `synthesize` node), the CLI crashed printing a character the Windows console could not
encode, and the process died. `eai agent --resume live-a01` started a new process, which printed
`[start] thread live-a01, resuming at ['verify']`, verified the saved answer and finished. The plan,
both specialists' 12 tool calls and 16 of the 17 model calls were not repeated. (The printing bug is
fixed: the CLI now replaces characters the console cannot show.)

**A deliberate kill on the demo estate.** The same question, with no model (every agent by rules),
`--thread demo-kill --crash-after impact_analyst`:

```
[step p1] impact_analyst: Walk the dependency graph for the objects in: If I rename owners.telephone, ...
    find_nodes({"query": "owners.telephone", "limit": 5}) -> 1 items
    impact({"id": "data:column:owners.telephone"}) -> 11 objects reached
  done: impact_analyst
[crash] killing the process after 'impact_analyst' (exit 137, no clean-up)
exit code: 137
```

Then `eai agent --resume demo-kill`, in a new process:

```
[start] thread demo-kill, resuming at ['check']
  done: check
[step p2] data_analyst: ...
    run_select(...) -> 1 rows
[step p3] code_analyst: ...
[verify] passed=True by ['code']
```

In the final state the `impact` call appears once and the plan was made once; the answer (11 affected
objects across SQL, Java and Power BI, and 10 of 10 owners with a telephone) is verified.

**The same in Docker, with PostgreSQL checkpoints (12 November 2026).** Inside the API container,
`eai agent ... --thread docker-kill-1 --crash-after impact_analyst` exited with code 137 after the Impact
Analyst; `eai agent --resume docker-kill-1` in a new process printed `resuming at ['check']` and
finished, verified. PostgreSQL held 12 checkpoints for the thread, and the saved state (read back through
`GET /api/agent/state`) has one `impact` call and one plan.

**A deliberate kill, tested on every run of the suite.** `tests/test_agents.py::test_a_killed_process_resumes_from_its_last_checkpoint`
starts `eai agent ... --thread kill-1 --crash-after impact_analyst` as a separate process. That process
ends itself with `os._exit(137)` (no clean-up, as if killed) right after the Impact Analyst's node is
checkpointed. The test then runs `eai agent --resume kill-1` in a new process and checks that:
- it resumed rather than starting again (no new plan);
- the Impact Analyst's `impact` tool call appears exactly once in the final state;
- the answer was verified.

## 3. A replan trace

Thread `live-replan`: "Query the sample database for how many rows Sales.Customers has, and list the
stored procedures that read that table." The trace, from `eval/reports/agent-live-replan.json` (reports are regenerated and kept out of Git):

| Node | What happened |
|---|---|
| plan (model) | p1 data_analyst: check whether Sales.Customers exists in the sample database and count its rows; p2 impact_analyst: find the stored procedures that read it |
| data_analyst | `list_tables` (10 tables and views), `find_nodes` (the graph knows `wideworldimporters.sales.customers`), `describe_table` (not found in the sandbox) |
| check | **Contradiction `not_in_sandbox`**: the graph has the table `data:table:wideworldimporters.sales.customers` in the wideworldimporters system; the sample database holds the petclinic system only, so it has no rows for it. Both sides cited: the graph node's passage [S2] and the database catalog [S1] |
| replan | Replan 1 of at most 2. The model's replan was cut off by the token limit, so the rule-based replan was used and recorded as such: no step added (the graph step was already planned), nothing dropped (the database step had already run) |
| impact_analyst | `find_nodes`, `impact` (164 objects reached), two searches |
| synthesize, verify | The answer says the sample database has no `Sales.Customers` (it holds PetClinic only), so no row count can be given, and lists the procedures that read the table, all cited; verified by code and by the model |

Since this run, structured replies (plans, replans, verdicts, tickets) get 4096 tokens instead of 2048,
because free reasoning models spend hidden reasoning tokens before they write the JSON.

The rule-based replans are tested offline in `tests/test_agents.py`:
- the mini estate's sample data has a `deliveries` table that its dependency graph does not know
  (`missing_in_graph`);
- the supervisor adds a Code Analyst step to find where it is defined, and the answer reports the
  disagreement.

## C1 against C2

From `eval/reports/agents-latest.json`, both configurations on `gemini-3.5-flash-lite`:

| Question | C1 facts | C2 facts | C2 notes |
|---|---|---|---|
| a01 rename `owners.telephone`: what breaks, how many owners have one | 0.75 | 1.0 | |
| a02 visits per month and the Power BI visuals that show them | 0.33 | 0.67 | |
| a03 where the owner search is implemented, which repository method | 1.0 | 1.0 | |
| a04 what reads WWI `Sales.Customers`, and how many customers | 0.0 | 0.5 | found that the sample database cannot hold WWI rows and replanned |
| **Mean** | **0.52** | **0.79** | |

Both configurations: every citation valid (4/4) and every answer verified (4/4), with 0.88 (C1) and 1.0
(C2) citation coverage. C1's "verified" is the code checks only; C2's adds the model verifier. C2 used
9.5 model calls and 4.5 tool calls per question against C1's 3.5 and 3.0, and took 48 s against 14 s.

## Free-only record

Every model call in these runs was served by a free model and recorded with its provider, served
model, tokens, finish reason and reported cost. OpenRouter reported a cost of 0 for each call; the key's
usage stayed at 0 credits. Gemini calls report no cost (recorded as "no cost information", never as a
verified $0); the key's Google project has no billing account.
