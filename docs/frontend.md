# Web frontend (Angular)

17 November 2026. The React workspace in `apps/web` was replaced by an Angular app with a new design.
It talks to the same FastAPI gateway; no API changed.

## Stack

- Angular 21.2 (CLI and build 21.2.29): standalone components, signals, `input()`/`output()`, the
  `@if`/`@for` control flow, OnPush everywhere and zoneless change detection.
- Lazy-loaded routes, one per page, with router-bound inputs (`/workspaces/:id`, `/lineage?target=`).
- `marked` renders answers as Markdown; Angular's sanitiser cleans the HTML. The Inter variable font is
  bundled (`@fontsource-variable/inter`), so nothing is loaded from a CDN.
- Vitest (through `ng test`) for unit tests.
- Node 20.19+ or 22.12+. `.npmrc` sets `legacy-peer-deps` (an npm resolver bug with Vitest's optional
  peers).

## Design

Navy, gold and white:

- a navy sidebar with a gold marker on the active page;
- white cards on a pale blue-grey canvas;
- gold for the main action and for citation chips;
- blue for links and focus rings.

The tokens are CSS variables in `src/styles.scss`:

| Group | Tokens |
|---|---|
| Navy | `--navy-950` to `--navy-700` |
| Blue | `--blue-600`, `--blue-500`, `--blue-50` |
| Gold | `--gold-700` (gold text on white), `--gold-500`, `--gold-400`, `--gold-300`, `--gold-100`, `--gold-50` |
| Layer colours | code, api, data, etl, bi, doc, ai |
| Status | ok, warn, bad |

The shared classes are also defined there: `.btn` (`.gold`, `.ghost`, `.danger`, `.sm`), `.card`,
`.pill`, `.badge`, `.layer`, `.note`, `table.data` and `label.field`.

## Layout

The app is chat-first, with saved conversations (since 17 November 2026; see
[answers-and-chat.md](answers-and-chat.md)).

```
apps/web/src/app/
  core/      api.ts (typed client and SSE reader), session (auth and status), chat (the open conversation
             and the history list), agent run (reducer)
  shared/    answer (Markdown and citation chips), answer-parts (text around a diagram block), flow-diagram
             (answer diagrams), icon, lanes (SVG lane diagram), source card, lineage view, map view, data view,
             answer trace
  layout/    shell: sidebar with New chat, conversation search and history, the tools, the user
  pages/     chat, overview, agents (+ approval card and inbox), workspaces, flow, map, lineage, data, memory, sign-in
```

| Page | What it shows |
|---|---|
| Chat (`/`, `/c/{id}`) | Streamed answers with the diagram drawn in place, citation chips that open the excerpt in a side panel, an "N sources" list with "Trace a cited source", Copy, 👍/👎 feedback (a thumbs-down becomes a candidate test case; see answers-and-chat.md), the model and time, and the source-review status. The answer appears as soon as it is written; "Checking sources…" shows while the review runs, and a note appears if the review corrected it. Quick answers get an "Explain more" button. A calculation shows "Computed from the data · numbers traced" with its SQL and rows. Composer with "Search in" and a Settings chip (model · length) that opens the Answer settings panel: model (default, local Ollama, free OpenRouter and Gemini models; unavailable ones disabled with the reason), answer length (Auto, Quick, Full), reasoning (local models), sources per answer and retrieval mode, kept in `localStorage`. `/ask` still opens it. |
| Overview | The estate at a glance: passages, graph objects, systems, the model, passages by layer, quick starts |
| Agent team | A live run: plan, tool calls, specialists' reports, contradictions, replans, the verifier, the evidence panel, approval and resume. A "Waiting for approval" list shows pending change requests (every one for an approver, a person's own otherwise) and opens any of them; `/agents?thread=ID` opens a run directly |
| Workspaces | One page per audience (software, Java, AI, product, data, BI) with its panels and maps |
| Data flow (`/flow`) | One system's whole flow, left to right: source tables, loads, warehouse, views, Power BI models and reports (`/api/graph/flow`). Drag boxes to rearrange them, hide a layer with its chip, use the minimap when the flow is larger than the frame, Expand to full screen (Esc closes), and click a box to trace it in Estate lineage. Answer diagrams in chat use the same component. |
| Impact map | What a change breaks, what an object depends on, its neighbours; drawn in lanes by layer |
| Estate lineage | The estate overview (by system or Power BI workspace) and focused traces, with source evidence and Mermaid/JSON export |
| Data | Verified data answers, defined business metrics, and quality checks linked to the reports they affect |
| Memory | Profile, conversations, the team glossary and lessons (shown only when memory is on) |
| Sign-in | Only when the API requires logins |

The sidebar lists the user's saved conversations (from `/api/history`), grouped Today, Yesterday, Previous
7 days, Previous 30 days and Older, with search, rename and delete. The open conversation and the agent run
live in services, so they survive moving between pages. The agent thread ID is kept in `localStorage`, so a
reload can resume the run.

## Run, test, build

```bash
cd apps/web
npm ci
npm run dev                  # http://localhost:5173; /api is proxied to EAI_API_URL (default :8000)
npm test -- --watch=false    # 40 unit tests
npm run build                # dist/, about 343 kB initial JavaScript and CSS (95 kB compressed)
```

Unit tests cover:

- citation linking and the click-to-cite behaviour;
- the chat page: the partial-answer and source-review notices, the diagram drawn in place of its block, the
  source side panel, and the new-chat suggestions;
- splitting an answer around its diagram block, reading the block, and the left-to-right layout;
- the history list's date groups, and restoring a saved answer;
- the agent-run reducer over a whole run, including a replan and an approval pause;
- the approval inbox: an approver opens a run started in another browser, and a requester cannot approve their own;
- the SSE reader with events split across network chunks;
- sign-in, and dropping the session on a 401.

The Docker image (`apps/web/Dockerfile`) builds the app and serves `dist/` with nginx, which:

- proxies `/api` to the API container with Server-Sent Events unbuffered;
- caches the hashed files for a year;
- never caches `index.html`.

## Verified

The checks below ran on 17 November 2026 against the local API (qwen3.5:9b on Ollama).

Each page was used in the browser:

- Ask: a streamed answer citing S2 and S6.
- Agent team: a verified run in 20 s.
- Data: an answer of 663 customers, and the quality checks with links to lineage traces.
- Map, lineage, workspaces and memory pages.
- Sign-in with logins required.

Both Playwright scripts were ported to the new pages and pass:

- `scripts/verify_estate_browser.cjs`: 7 checks on the synthetic CommerceOps estate;
- `scripts/verify_new_sources_browser.cjs`: 7 checks on the merged index.

The production build is within its size budgets.

Not verified here:

- the Docker image build;
- a full pass on phone-sized screens (the layouts collapse to one column below 1100 px, but each page was
  not checked at phone width).

## A build quirk to know

Two components in one file with identical inline `styles` make the Angular CLI (21.2.29) leave one
stylesheet build open, so `ng build` writes its output and then never exits. `shared/icon.ts` therefore
uses a host `style` attribute and SVG sizes instead of inline styles. Keep inline styles unique per file.
