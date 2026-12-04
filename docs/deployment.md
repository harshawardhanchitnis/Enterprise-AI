# Capstone deployment and verification

## Start the stack

From the repository root, run `docker compose up --build`. The first run needs network access to fetch sample projects and download the models used for indexing. The `estate-init` service installs the SQLite databases, verifies the packaged checksums, builds the index if needed and generates demo accounts. Subsequent starts reuse the index and databases. Use the [native setup](../README.md#run-locally) on machines without Docker.

| Open locally | Use it for |
| --- | --- |
| [Web app](http://127.0.0.1:8080/) | Review the indexed sources, ask questions and inspect approvals. |
| [API health](http://127.0.0.1:8000/api/health) and [metrics](http://127.0.0.1:8000/metrics) | Check API status and inspect metric output. |
| [Grafana](http://127.0.0.1:3000/d/enterprise-ai) | Open the Enterprise AI operations dashboard. Explore recent traces through the Tempo data source. |
| [Prometheus alerts](http://127.0.0.1:9090/alerts) | See pending, firing and resolved alert state. |

Read the generated demo sign-ins with `docker compose exec api cat /app/data/demo-users.txt`. The review stack binds its published ports to loopback. Grafana starts with its standard local initial administrator login and prompts for a password change. Internal services have no published host ports.

For full model-generated answers, configure a free model using the [environment template](../.env.example) and keep the keys in your ignored `.env` file. For a host Ollama installation reachable from Docker Desktop, set `OLLAMA_BASE_URL=http://host.docker.internal:11434/v1` and select the local model. With the API running, inspect the model picker to confirm which profiles are available.

Stop the stack with `docker compose down`. The named volumes retain the databases, index, demo users, and logs. To rebuild the source index after a dataset or settings change, stop the stack, set `EAI_REINDEX=1` for the next start and run `docker compose up --build`. Clear the variable after that run.

## Use the classifier with the Docker team image

From the repo root, use the native Python environment to run `eai guard download`. This downloads the pinned classifier into `data/models/prompt-injection/`. For a local team image already downloaded, run the following from Git Bash.

```bash
docker compose -f docker/team/compose.yaml -f docker/team/compose.guard.yaml up -d --pull never
```

The second Compose file mounts the classifier read-only at the path the team image expects. Include it when recreating the team container after a configuration change. [Team image configuration](../docker/team/compose.yaml) · [Classifier mount](../docker/team/compose.guard.yaml)

## Monitoring and tracing

The dashboard shows API availability, requests, errors and response latency, along with model and tool outcomes and latency. Prometheus raises `EnterpriseAIApiDown` when the API target stays unreachable for 15 seconds. In a test stack, stop only the API with `docker compose stop api`. Wait for the alert to fire, then use `docker compose start api` to restore it and check that the alert clears. The stack shows alert state in Prometheus. An external notification destination is optional infrastructure.

The API sends OpenTelemetry traces to local Tempo. An API or evaluation trace can contain model-attempt and tool-call spans, including failures and denied tool calls. Span attributes contain operational metadata such as route, provider, model and tool name. Prompts, returned content, SQL, credentials and approval tokens stay out of the trace attributes. For a team-owned Langfuse project, set `EAI_LANGFUSE_URL`, `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` in the local environment. This adds an exporter without removing the local Tempo exporter.

## MCP services

Knowledge Search, Knowledge Graph, Data Sandbox and Change Desk each run in their own authenticated Streamable HTTP service. The API uses the existing tool permission, budget and audit hooks. Change Desk checks the stored approval against the exact payload and uses a request-scoped idempotency key. Native development and editor integrations still use the local MCP or standard-input routes.

## Development evaluation gate

The [CI workflow](../.github/workflows/ci.yml) runs all 20 development cases in the C0 arm using only free-tier `gemini-3.5-flash-lite`. It checks exact case coverage, usable responses from that model, and a 25% task-pass floor. It uploads the run even if the gate fails.

Gemini's answers vary between runs even at temperature 0.1. On the same code, CI run #40 in the project's earlier repository scored 4 of 20 and failed the floor, and CI run #41 scored 6 of 20 (both runs have since been removed from the Actions history); four questions flipped between them, with no provider errors. So when the first run falls below the floor, CI scores the 20 development cases once more with fresh answers, and the gate fails only when both runs fall short. A real regression fails both. A run with the 100% floor below fails without a second run, and the replay job re-checks a second run when its source has one. The model-backed job runs on the trusted `main` branch and reads `GEMINI_API_KEY` from GitHub Actions secrets. Python and web checks also run on pull requests. The historical E1–E4 results document their original model and configuration separately.

| Run | Outcome |
| --- | --- |
| Local Gemini 3.5 Flash-Lite development run and 25% floor | 7 of 20 passed. Gate exited 0. |
| Same Gemini records and a stricter 100% floor | 7 of 20 passed. Gate exited 1 because 20 passes were required. |
| [GitHub Actions CI #3: 100% floor on `c440e30`](https://github.com/harshawardhanchitnis/Enterprise-AI/actions/runs/46872431192) | Gemini scored 6 of 20. The gate reported "Development gate failed. 6/20 passed, minimum 20" and exited 1, so the run failed. All 20 scored answers are in the workflow artifact. |
| [GitHub Actions CI #4: 25% floor replay of CI #3](https://github.com/harshawardhanchitnis/Enterprise-AI/actions/runs/46878393345) | The gate re-checked those same 20 saved answers without new model calls and reported "Development gate passed. 6/20 passed, minimum 5". The workflow passed. |

Run **CI** manually on `main` with **Use a 100% floor to demonstrate a failed gate** enabled to capture the failure in GitHub Actions. Leave the input at its default for the normal floor. To check both thresholds against identical saved answers, enter the completed source run ID in **Optional completed run ID for checking the gate on its saved answers**. The replay verifies the source run and checks the artifact in a separate job. It makes no new model calls. Leave the run ID empty to score fresh answers.

## Deployment checks

For a separate MacBook, use the [clean-machine commands and evidence checklist](clean-machine-macos.md).

### Clean install on a MacBook (23 November 2026)

**Pass: all seven items of the evidence checklist.** A MacBook that had never run the project cloned `main` at `c34a963` from GitHub and started everything with one `docker compose up`. The model was free-tier `gemini-3.5-flash-lite` only. The run took about 39 minutes from clone to stop, and no project file was changed. The evidence, with its own [RESULT.md](submission/mac-clean-install/RESULT.md), is in [submission/mac-clean-install](submission/mac-clean-install/).

| Check | Result |
| --- | --- |
| Machine | macOS 27.2.1, Apple M1 (arm64), 8 GB memory. Docker Desktop 4.100.1, engine 29.9.3, Compose v5.7.1 |
| First start | The bootstrap fetched the estate and indexed 2,440 passages, 4,527 graph nodes and 8,597 edges in 354 s, then downloaded the injection classifier and exited 0 |
| Services | All four MCP services, the API, Qdrant and PostgreSQL healthy; web, Prometheus, Grafana and Tempo up |
| Systems | Nine listed on Overview ([screenshot](submission/mac-clean-install/nine-systems.png)) |
| Agent request | The PetClinic `owners.telephone` impact question finished in 291 s with a verified answer, 7 of 7 claims cited ([screenshot](submission/mac-clean-install/agent-answer.png)) |
| Trace | Trace `e4335fec868b5e987eb7a52f9cd3eccd`: POST `/api/agent` 200, with `eai.http`, two `eai.tool` and the successful `eai.model` spans naming `gemini-3.5-flash-lite` ([screenshot](submission/mac-clean-install/grafana-trace.png)) |
| Alert | With the API stopped, `EnterpriseAIApiDown` fired; after the restart it cleared, `up` returned to 1 and health was ok ([firing](submission/mac-clean-install/alert-firing.png), [cleared](submission/mac-clean-install/alert-cleared.png)) |

Two problems, both recorded with their logs:

- **Out of memory at Docker's 4 GB default.** `knowledge-search` was killed (exit 137) and the API exited 3. With Docker Desktop's memory raised to 6 GB, the same command started everything in 44 s. The running stack uses about 4.6 GB, so the clean-machine page now asks for 6 GB before starting.
- **Gemini 503s.** Three model calls failed with Google's temporary 503 errors. The application's retries recovered, and one specialist's report fell back to rule-based text, which the answer shows.

The evidence was checked for secrets before it was added: it contains none of the project's key values and no key, token or password patterns.

The check used new Docker volumes and the current working tree. Its first bootstrap indexed 2,379 passages, 4,438 graph nodes and 8,496 edges. The web proxy accepted a generated demo account and listed eight systems. Read-only calls through the deployed Data Sandbox returned 10 PetClinic owners, 3 CommerceOps sales-fact rows, 73,595 WideWorldImporters orders and 594 Cedarline sales-fact rows. The Change Desk refused an invalid or superseded approval and reused the same ticket on repeat. The monitoring check observed the API-down alert fire and clear after restart. Tempo returned an API trace containing both model and tool spans.

An explicit Power BI measure question in Chat returned a 91.21710526% Collection Rate for West Hills in May 2025. The generated SQL used the requested region and month boundaries, and the result matched a separate read-only query. The free-form Data page returned a rounded 91% for a paraphrase. The Data API returned 403 for a signed-in developer without the data role.

Grafana returned the six provisioned panels. A local test receiver decoded an authenticated Langfuse OTLP request with model and tool metadata. The bootstrap check used the rule-based guard configuration without downloading the optional classifier. Ingestion by a team-owned Langfuse project still needs its own run. These local checks cover the public and synthetic estate.
