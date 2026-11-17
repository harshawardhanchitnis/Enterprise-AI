# Explanatory answers, table profiles, answer diagrams and the chat UI

17 November 2026. On the Cedarline Fiber sample, asked "Provide me 10 main tables and explain why they are the
main tables", this system opened with "The provided evidence does not contain enough information…", listed five tables and put a
citation chip after every clause. A request for "steps to prepare a Power BI presentation" was also hedged.
The owner asked for longer explanatory answers, better diagrams, better-prepared SQL tables, and a
chat interface with saved conversation history.

## What was wrong

- **The prompt pushed the model to hedge.** It asked the model to "explain a shortfall" and never to present
  a ranking as official. The source review then asked for a rewrite that "says which fact is unavailable".
  With eight passages for a ten-table question, the result was a disclaimer.
- **Nothing in the index described the estate as a whole.** There was no list of a system's tables. There was
  no single passage joining a table's columns, grain, load, readers and Power BI use.
- **Several question types never reached the model.** Fixed templates answered inventory, overview and
  snapshot questions with short, mechanical text. Diagram requests got one line ("Architecture for X…") and
  the whole estate map.
- **The source review almost never ran.** The local model returned its findings as objects, or ran past
  1,200 tokens, so the verdict did not parse and every answer showed "unchecked".

## What changed

### Table profiles and a data catalog (`src/eai/catalog.py`)

At ingest, after the graph is built, every SQL table and view of every system gets a **table profile**
passage. The profile gathers:

- columns and the primary key;
- the data-dictionary layer, business area and grain;
- the row count and three sample rows from the read-only sample database;
- the tables it references and the tables that reference it;
- the load script, and the tables its INSERT or MERGE statement reads;
- the views that read it, the business metrics, and the Power BI model tables, measures and report pages it
  feeds.

Every system also gets **data catalog** passages:

- an overview, with counts by layer, business areas, the load flow (target ← sources) and the reports fed;
- a "central tables" ranking with the reason for each rank;
- one listing per layer.

The ranking is structural: what a table feeds, what it is built from, and how many tables reference it. Its
text says so. Every line comes from indexed definitions or verified graph edges.

On the full index this generates 302 passages: 265 table profiles and 37 catalog passages, for Cedarline (133),
WideWorldImporters (123), the sales warehouse (21), PetClinic (14) and CommerceOps (11). With Cedarline's
own 361 passages, the index grew from 1,644 to 2,307 passages.

### Evidence selection (`src/eai/retrieval/discovery.py`)

- Broad questions about a dataset, overview questions and table inventories start with the system's catalog
  overview and central-tables passages. When no system is chosen, only the catalogs of the systems the best
  hits come from are used.
- A selected or named table brings its profile as its main evidence. The separate DDL, dictionary and
  related passages are then left out, so each passage keeps a usable share of the 16k context.

### The answer prompt (`prompts/answer_assistant.yaml`, v2)

The prompt asks for a teacher's answer:

- a direct answer first, then `###` sections, numbered lists and tables, usually 300 to 900 words;
- numbered steps for how-to questions;
- a confident choice of "main" items with a one-sentence basis;
- one citation group per sentence or bullet;
- never an opening disclaimer. A short final "What the sources don't show" section appears only for a detail
  the user actually asked for.

The asset-type rules from the earlier work stay: views are not tables, snapshots are not live results, and a
workspace alias is not a second asset. When a fixed template applies and a model is configured, the
template's text becomes **prepared facts** in the prompt, and the model writes the full answer around them.
Without a model, the template is still the answer.

### Diagrams (`src/eai/answer/diagram.py`, `apps/web/src/app/shared/flow-diagram.ts`)

The model adds a `diagram` block (`NODE|label|kind`, `EDGE|from|to|relationship`) for flows, lineage,
architecture or a diagram request.

The server resolves each label to a graph node in the question's scope and marks each edge:

- **confirmed:** the graph has a path of at most three hops, or a load statement reads one object to fill
  the other;
- **unconfirmed:** neither.

When a diagram was asked for and none was drawn, the server builds one from the graph. A diagram request is
now answered in full, like any question, and links to that system's estate lineage.

The page draws the diagram in place, left to right by flow:

- unconfirmed edges are dashed, and the frame counts them;
- a node found in the index opens it in Estate lineage;
- it pans, zooms and fits the width, and copies as Mermaid.

### The source review

The review now:

- keeps findings returned as objects;
- drops the claims the reviewer itself marks as supported;
- recovers the verdict and the complete findings from a reply cut off by the output limit;
- has 2,000 tokens and at most six findings.

The reviewer prompt accepts general product steps worded as guidance, and accepts a reasoned choice of main
items. A rewrite keeps the draft's structure and tone and changes only the flagged claims. The review is
done by the same local model, not by a person.

### Chat history (`src/eai/history.py`) and the chat UI

The server keeps every conversation per user in `data/history.db`: each question and the full answer with its
sources, citations and diagram. The API:

| Endpoint | Purpose |
|---|---|
| `GET /api/history?q=` | The user's conversations, newest first; `q` searches titles and messages |
| `GET /api/history/{id}` | One conversation with its messages |
| `PATCH /api/history/{id}` | Rename it |
| `DELETE /api/history/{id}` | Delete it, and the model's memory of it |
| `POST /api/feedback` | Thumbs up or down (or clear) on one answer; keeps a copy of the question and answer |
| `GET /api/feedback?rating=down` | Every rating, newest first (approvers only) |

**Feedback.** Every answer has 👍 and 👎 buttons. A rating is stored per user and answer, with a copy of the
question and answer, so it survives deleting the conversation; "forget me" deletes it. `eai feedback list`
shows the ratings, and `eai feedback export` appends each thumbs-down question to
`eval/golden/candidates-from-feedback.jsonl` as a draft case (split `candidate`) for a person to complete:
kind, the facts it must mention, the files it must cite and a reference answer. A draft is never scored as
it is, and a finished one goes only into a set that has not been scored yet.

Other details:

- `POST /api/chat` saves both turns, including a stopped or failed answer.
- The page names a new conversation itself, so a stopped first answer stays in the same conversation.
- Another user's conversation ID is refused with 403.
- "Forget me" deletes the history too.

The web app is now chat-first:

- **Sidebar:** New chat, conversation search, and the history grouped Today / Yesterday / Previous 7 days /
  Previous 30 days / Older, with rename and delete. The tools (Overview, Agent team, Data, Estate lineage,
  Impact map, Workspaces, Memory) sit below.
- **Addresses:** `/` is a new chat and `/c/{id}` a saved one (`/ask` still works).
- **Answers:** they read as prose beside the mark, with the diagram in place. Each has Copy, "N sources"
  (a compact list that also holds "Trace a cited source"), model and time, and the review status.
- **Citations:** clicking one opens the excerpt in a side panel.

### Cedarline in the main configuration

`config/settings.yaml` now indexes Cedarline (three sources) and opens `Sample Data/Cedarline.sqlite`
read-only as its sample database. The folder is in the repository; without it these
sources are skipped at ingest. `config/cedarline-example.yaml` remains for an isolated walkthrough.

## Results on the owner's questions

These are local runs, on `qwen3.5:9b` through Ollama with a 16k context, on the full index, scoped to
Cedarline.

| Question | Before | After |
|---|---|---|
| 10 main tables and why | A disclaimer, then 5 tables | 1,004 words in 105 s (first words at 13 s). The 6 dimensions and 4 facts, each with grain, sources, readers and the Power BI measures and pages it feeds. A 23-node diagram with 24 of 28 edges confirmed. |
| Steps to prepare a Power BI presentation | "The evidence does not contain explicit step-by-step instructions…" | 660 words in 77 s. Opening the `.pbip` files and refreshing the embedded snapshot, the shared semantic model, the `Sales` and `Tickets` tables and their measures, next steps, and a 7-node diagram with 6 of 6 edges confirmed. |
| Data flow from source orders to Completed Net Sales (in the browser) | Not run before | 578 words in 47 s. A 7-node diagram with 5 of 6 edges confirmed, and a link to the Cedarline lineage. |
| `dw.fact_invoice`: grain, sources, uses | Not run before | 738 words in 103 s. An 11-node diagram with all 10 edges confirmed. The source review flagged four claims, shown under the answer. |

Costs and limits:

- Long answers take 45 to 105 seconds on the local model; the first words appear within 4 to 17 seconds.
- The source review adds a few seconds, and a rewrite, when one is needed, adds a full generation.
- Some reviewer findings are nitpicks or misreadings of a cut excerpt. They are shown, not hidden.
- An unconfirmed diagram edge is not necessarily wrong: it is one the graph and the load statements cannot
  show.

## Checks

- Python: the full suite passes (one existing opt-in test skipped), and `ruff` is clean. The new tests in
  `tests/test_catalog_history.py` cover:
  - profiles, and the catalog ranking;
  - checking diagram edges, and building a diagram from the graph;
  - the history store and API;
  - reviewer replies that are cut off or returned as objects.
- Earlier regression tests pinned the old prompt and the old diagram behaviour. They were updated to the new contract:
  the prompt version, a full answer for a diagram request, a 403 for another user's conversation ID, and the
  wiki link check limited to wiki edges.
- Web: 30 unit tests pass and the production build is within budget. The old Ask page and its tests were
  replaced by the chat page and `chat.spec.ts`, which keeps the coverage and review notices.
- Browser: `verify_estate_browser.cjs` (7 checks) and `verify_new_sources_browser.cjs` (7 checks, now through
  a new chat, the saved `/c/…` address and the sources panel) both pass.
- Held-out set v2, one run on the new index (agent team, frozen baseline retrieval): **24 of 36**, against 23
  on the last single run and 24 to 26 on the three final repeats. Two cases gained, one lost (V28, where a
  profile outranked the statement holding a `LEAD` detail). See the end of [accuracy-work.md](accuracy-work.md).
