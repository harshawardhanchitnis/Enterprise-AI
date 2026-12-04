<p align="center">
  <img src="apps/web/public/favicon.svg" alt="" width="60" />
</p>

<h1 align="center">Enterprise AI Assistant</h1>

<p align="center">
  <strong>Ask about your code, databases, ETL and Power BI in one workspace.</strong>
</p>

<p align="center">
  IIT Bombay e-PGDCSAI capstone
</p>

<p align="center">
  <a href="#try-the-demo">Try the demo</a> ·
  <a href="#run-locally">Run locally</a> ·
  <a href="#evaluation">Evaluation</a> ·
  <a href="Project%20Report%20-%20Enterprise%20AI%20-%20IIT%20Bombay%20Capstone%20Project.pdf">Project report (PDF)</a>
</p>

![Enterprise AI Assistant answering a Cedarline warehouse question and showing the cited source excerpt](docs/screenshots/cedarline-cited-answer.jpg)

## Problem and solution

A question about a dashboard or a schema change can send an engineer through several codebases, SQL definitions, scheduled jobs, ETL packages and BI models. Enterprise AI brings those sources into one searchable workspace, with a dependency graph for tracing how they connect.

The model interprets the question and explains the evidence. Code checks the SQL, computes supported measures, traces dependencies and enforces tool permissions. When an authorized user requests a change ticket, a reviewer decides whether its exact payload can reach the mock tracker.

## Key capabilities

| Capability | What you can do |
| --- | --- |
| **Evidence-backed chat** | Scope a question to one system, switch between Quick and Full answers, open file-and-line citations and return to saved conversations. A source review checks whether the cited excerpts support the generated claims. |
| **Data flow and impact** | Trace upstream data or downstream dependencies across SQL, Java, job schedules, SSIS, dbt and Power BI. Inspect the evidence behind confirmed and possible links. |
| **SQL and business metrics** | Run bounded, validated SELECTs against a read-only sample database. Inspect the filters, SQL and returned rows. Review a proposed SELECT against schema and metric rules. |
| **Power BI** | Inspect model and visual metadata, translate supported DAX measures into SQL, review model findings and reconcile a measure against SQL and an embedded snapshot when available. |
| **Operations** | Inspect SQL Agent job metadata, sample run history, freshness, quality checks and runbooks. The CommerceOps sample shows how these connect to the warehouse and reports. |
| **Agent team and approval** | Watch a supervisor and specialists plan, call tools and verify findings. Resume a checkpointed run. Approve, edit or reject the exact proposed change ticket. |

## Try the demo

Select a system in **Search in** before asking. Choose **All systems** for a question that genuinely spans multiple systems.

| System | Try asking | What to inspect |
| --- | --- | --- |
| Cedarline | What is the grain of `dw.fact_sale_line`? Can one order appear in several rows? | Open a citation and verify the table grain in the excerpt. |
| Cedarline | For January 2025 in East Reach, how many completed orders were there and what were completed net sales in USD? | Check the date, region and status filters, the distinct order count and the result rows. |
| PetClinic | What breaks if I rename `owners.telephone`? | Open Impact map and follow the confirmed relationships into views and BI assets. Inspect possible links separately. |
| Shopizer | Which endpoint changes the status of an order? | Follow the source citation into the controller and inspect the code path. |

For an approval demo, run the PetClinic question in **Agent team** with ticket proposals enabled. Sign in as the approver to inspect the payload. Editing the ticket sends it back for approval. [Chat and evidence guide](docs/answers-and-chat.md) · [Agent workflow](docs/agent-graph.md)

## Architecture

```mermaid
flowchart LR
    S["Code, SQL, ETL, BI and docs"] --> I["Parse, redact and index"]
    I --> K["BM25 and Qdrant"]
    I --> G["Dependency graph"]
    UI["Angular workspace"] --> API["FastAPI"]
    API --> R["Scoped retrieval"]
    API --> T["Checked tools"]
    API --> A["LangGraph agent team"]
    K --> R
    G --> T
    DB["Read-only SQLite samples"] --> T
    A --> T
    R --> O["Answer, sources and results"]
    T --> O
    A --> H["Exact-payload approval"]
    H --> M["Mock change tracker"]
```

| Layer | Technology |
| --- | --- |
| Web and API | Angular 21, TypeScript, FastAPI and Server-Sent Events |
| Retrieval | Identifier-aware BM25, BGE embeddings, Qdrant, Reciprocal Rank Fusion and a Jina cross-encoder reranker |
| Connectors | sqlglot and a T-SQL fallback, tree-sitter Java, Python AST, SSIS XML, dbt, OpenAPI, TMDL, PBIR and PBIX |
| Orchestration | LangGraph checkpoints and four FastMCP servers for search, graph, data and change requests |
| Storage | SQLite for local samples, graph and checkpoints. Docker Compose uses Qdrant and PostgreSQL services. |
| Models | Local Ollama or the configured free OpenRouter and Gemini chain |

Indexed passages retain source paths and line ranges. Graph links carry their evidence. A citation points you to a passage, and the source review estimates whether that passage supports the answer. A traced number comes from returned rows. Check the query’s grain, filters, units and dates to decide whether it answers the business question.

## Datasets

| System | Included in the demo | Queryable sample |
| --- | --- | --- |
| **Cedarline Fiber** | Synthetic fibre-provider source CSVs, SQL Server scripts, warehouse, reporting views and two Power BI reports sharing a model | SQLite in [Sample Data](Sample%20Data), 53,531 rows |
| **CommerceOps** | Synthetic retail warehouse, jobs, SSIS, operational checks, scripts and shared BI models | Packaged SQLite, 19 rows |
| **Spring PetClinic** | Spring code and REST specification, plus team-authored analytics views and a Power BI report | Packaged SQLite, 47 rows |
| **WideWorldImporters** | Microsoft SQL Server projects, SSIS, Power BI reports and team operating notes | Packaged SQLite archive, 1,403,473 rows |
| **Shopizer** | Java e-commerce order workflow | Code and metadata |
| **Sales warehouse** | Bronze, silver and gold SQL, SSIS, a Power BI report and upstream CSV extracts | Lineage and metadata |
| **dbt-codegen** | dbt integration-test models, sources, seeds and tests | Source files and seed fixtures |
| **Dagster orders** | Python orchestration (Dagster assets and schedules) driving dbt models, plus a forecast | Code and lineage |
| **WWI wiki** | Microsoft documentation linked to named WideWorldImporters assets | Use the WideWorldImporters sample for data queries |

The setup fetches eight public upstream repositories. Five are pinned by the script: Shopizer, the sales warehouse, dbt-codegen, the Dagster example and the WWI wiki. Spring PetClinic, PetClinic REST and Microsoft SQL Server Samples can change upstream. Keep `data/repos/fetched.json` with any evaluation that depends on their revisions. [Dataset manifest](datasets/README.md) · [Licences](demo-estate/LICENSES.md) · [Add a dataset](docs/dataset-onboarding.md)

## Start the capstone stack

From the repository root, with Docker Compose available, run:

```sh
docker compose up --build
```

The first run fetches the source projects, installs the sample databases, builds the index and generates demo accounts. Open [the web app](http://127.0.0.1:8080/). Read the generated credentials locally with `docker compose exec api cat /app/data/demo-users.txt`. The app also runs without a hosted model key. [Startup, model settings and deployment checks](docs/deployment.md)

## Run locally

### Prerequisites

- Git and Python 3.11 or newer.
- Node.js 22.12+ or 20.19+ on a compatible release line. See [the web package’s engine requirements](apps/web/package.json).
- Internet access for the first install and dataset fetch. Ollama is optional for local answer generation.
- On Windows, use a short checkout path such as `C:\dev\Enterprise-AI` so Python can read deeply nested Microsoft sample files.

### 1. Clone and install

Run from a short parent directory. In VS Code, open the cloned folder and select its `.venv` Python interpreter.

```powershell
git clone https://github.com/harshawardhanchitnis/Enterprise-AI.git
cd Enterprise-AI
git config core.hooksPath .githooks
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[ml,powerbi,dev]"
```

On macOS and Linux, use `source .venv/bin/activate`.

### 2. Choose a model

For hosted models, copy `.env.example` to `.env` and add your own provider key. Use a free-tier account and keep keys local. The pre-commit hook checks for secret-shaped lines and blocks `.env` files.

| Option | Setup |
| --- | --- |
| **OpenRouter** | Set `OPENROUTER_API_KEY`. The configured primary is `nvidia/nemotron-3-ultra-550b-a55b:free`. |
| **Gemini** | Set `GEMINI_API_KEY`. After confirming the key belongs to a Free tier project, set `GEMINI_FREE_TIER_CONFIRMED=yes`. |
| **Ollama** | Run `ollama pull qwen3.5:9b`, start Ollama and select the local model in chat. |
| **Evidence-only** | With no usable answer model, supported routes return retrieved excerpts or use rule-based agent steps. |

The web model picker shows available profiles. Hosted models receive the question and relevant evidence. Use the local model for approved sensitive work. [Model chain and settings](config/settings.yaml) · [Environment template](.env.example)

### 3. Prepare data and demo accounts

```powershell
python scripts/fetch_demo_estate.py
python scripts/install_datasets.py
eai ingest
eai users seed-demo
```

The installer verifies packaged database checksums. The first ingest downloads the embedding and reranking models. If Windows Git reports a filename length error during fetch, use a dedicated PowerShell terminal for the following commands:

```powershell
$env:GIT_CONFIG_COUNT = '1'
$env:GIT_CONFIG_KEY_0 = 'core.longpaths'
$env:GIT_CONFIG_VALUE_0 = 'true'
python scripts/fetch_demo_estate.py
```

### 4. Start the API and web app

Run the API from the repository root with the virtual environment active:

```powershell
eai serve
```

In a second terminal:

```powershell
cd apps/web
npm ci
npm run dev
```

Open [the web app on port 5173](http://localhost:5173/) (use `localhost`: on Windows the web dev server listens only on the IPv6 loopback, so `127.0.0.1:5173` is refused). The API listens on port 8000. Use the password generated in `data/demo-users.txt` for `ravi` (developer and data), `dev` (developer) or `asha` (approver). If an existing demo password is lost, set a new one with `eai users password ravi`. Accounts made with "Create account" on the sign-in page get the developer and data roles. Approver is never given that way, or one person could approve their own change from a second account; give it with `eai users roles NAME --role developer --role data --role approver` (the command sets the whole list).

Stop the API before rebuilding the embedded Qdrant index with `eai ingest`. Use Ctrl+C in each terminal when you finish.

## Evaluation

These are recorded runs on public and synthetic samples. Unless a row says otherwise, they used local Qwen 3.5 9B. Grading was done by an reviewer, as described in the project report.

| Measure | Enterprise AI | Reference |
| --- | --- | --- |
| 79 held-out questions in Chat, free Nemotron 3 Ultra (2 Dec 2026) | 66 correct (84%); 55 also passed the strict code check (70%) | One run, on questions looked at before. [Limits of these numbers](docs/evaluation-report.md#10-december-2026-results-the-free-hosted-model-on-held-out-v3) |
| Six mixed Cedarline questions | 6/6 full answers in each of three runs; median answer time 16.1 s | |
| SQL and Power BI, 30 frozen questions | 28/30 full answers in each of three runs | |
| Evidence retrieval on 63 labelled queries (24 Nov 2026) | Recall@5 of 0.865 and MRR 0.653 with the default (hybrid, fused reranking, rewriting) | BM25 alone 0.667; hybrid with rewriting but no reranker 0.889 recall, 0.601 MRR. On the first 32 queries the default scored 0.906 |

The E1–E4 reports document agent performance, safety, lessons and graph ablations, including the cases that failed. [SQL and BI evaluation](docs/sql-and-powerbi.md) · [E1–E4 results](docs/evaluation-report.md)

### Capstone status and limitations

The project report shows how each IIT Bombay requirement is met, with its evidence. The Compose deployment runs four separate MCP services, an operations dashboard, model and tool traces and an API-down alert. The CI gate scores 20 development questions, and a recorded run with a higher threshold shows it failing. [Deployment evidence](docs/deployment.md) · [Submission checklist](docs/capstone-submission.md) · [Project report (PDF)](Project%20Report%20-%20Enterprise%20AI%20-%20IIT%20Bombay%20Capstone%20Project.pdf)

Lineage coverage depends on indexed evidence and supported expressions. Live Power BI tenant access and Desktop refresh remain separate checks. The demo uses a mock tracker for approved writes. The safety evaluation recorded both an attack that passed the defences and clean questions that were blocked. [Operations verification](docs/estate-operations.md) · [Threat model](docs/threat-model.md) · [Memory policy](docs/memory-policy.md)

## Repository structure

| Path | Contents |
| --- | --- |
| [`src/eai/`](src/eai) | Python connectors, ingestion, search, graph, answers, tool services, agents and API |
| [`apps/web/`](apps/web) | Angular workspace, chat, data and graph views |
| [`config/`](config) and [`prompts/`](prompts) | Source registrations, models, retrieval settings and versioned prompts |
| [`demo-estate/`](demo-estate), [`Sample Data/`](Sample%20Data) and [`datasets/`](datasets) | Guides, project samples, sandbox packages and checksums |
| [`scripts/`](scripts), [`tests/`](tests) and [`eval/`](eval) | Setup, tests, frozen cases and experiment runners |
| [`docs/`](docs) | Implementation guides, evaluation findings and capstone evidence |
| `data/` | Local fetched projects, index, sandboxes, checkpoints and user state |

## Development and verification

```powershell
python -m pytest -q
ruff check src tests scripts
npm --prefix apps/web test -- --watch=false
npm --prefix apps/web run build
```

<details>
<summary>CLI and API reference</summary>

Use `eai --help` for the full command list and `eai <command> --help` for arguments.

| Command | Purpose |
| --- | --- |
| `eai search "where are owners validated?" --system petclinic` | Run scoped evidence retrieval. |
| `eai impact owners.telephone --schema-only` | Trace schema dependencies. |
| `eai agent "what breaks if owners.telephone is renamed?" --system petclinic` | Ask the agent team from the terminal. |
| `eai agent --resume THREAD_ID` | Continue from a checkpoint. |
| `eai mcp knowledge-search` | Start a typed MCP server over stdio. |
| `eai eval-retrieval --scope labelled` | Run labelled retrieval evaluation. |

| Endpoint | Purpose |
| --- | --- |
| `GET /api/status`, `GET /api/models` | Inspect the index and available model profiles. |
| `POST /api/search`, `POST /api/chat` | Retrieve evidence or stream a chat answer. |
| `POST /api/data/ask`, `POST /api/sql/review` | Run a checked data answer or review a proposed SELECT. |
| `GET /api/graph/flow`, `POST /api/graph/column-impact` | Read a system flow or trace a column change. |
| `POST /api/powerbi/measure`, `GET /api/powerbi/model-review`, `POST /api/powerbi/reconcile` | Calculate, inspect or reconcile supported BI assets. |
| `POST /api/agent`, `POST /api/agent/resume`, `GET /api/approvals` | Start or resume an agent run and inspect approval requests. |

See FastAPI’s [local OpenAPI interface](http://127.0.0.1:8000/docs) for request schemas.

</details>

## Documentation

- [Project and capstone report (PDF)](Project%20Report%20-%20Enterprise%20AI%20-%20IIT%20Bombay%20Capstone%20Project.pdf)
- [Web workspace](docs/frontend.md) and [answers and citations](docs/answers-and-chat.md)
- [SQL and Power BI tools](docs/sql-and-powerbi.md) and [estate operations](docs/estate-operations.md)
- [Evaluation report](docs/evaluation-report.md) and [experiment log](docs/experiment-log.md)
- [Dataset onboarding](docs/dataset-onboarding.md) and [new-source validation](docs/new-sources-validation.md)
