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

## Monitoring and tracing

The dashboard shows API availability, requests, errors and response latency, along with model and tool outcomes and latency. Prometheus raises `EnterpriseAIApiDown` when the API target stays unreachable for 15 seconds. In a test stack, stop only the API with `docker compose stop api`. Wait for the alert to fire, then use `docker compose start api` to restore it and check that the alert clears. The stack shows alert state in Prometheus. An external notification destination is optional infrastructure.

The API sends OpenTelemetry traces to local Tempo. An API or evaluation trace can contain model-attempt and tool-call spans, including failures and denied tool calls. Span attributes contain operational metadata such as route, provider, model and tool name. Prompts, returned content, SQL, credentials and approval tokens stay out of the trace attributes. For a team-owned Langfuse project, set `EAI_LANGFUSE_URL`, `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` in the local environment. This adds an exporter without removing the local Tempo exporter.

## MCP services

Knowledge Search, Knowledge Graph, Data Sandbox and Change Desk each run in their own authenticated Streamable HTTP service. The API uses the existing tool permission, budget and audit hooks. Change Desk checks the stored approval against the exact payload and uses a request-scoped idempotency key. Native development and editor integrations still use the local MCP or standard-input routes.

## Development evaluation gate

The [CI workflow](../.github/workflows/ci.yml) runs all 20 development cases in the C0 arm using only free-tier `gemini-3.5-flash-lite`. It checks exact case coverage, usable responses from that model, and a 25% task-pass floor. It uploads the run even if the gate fails. The model-backed job runs on the trusted `main` branch and reads `GEMINI_API_KEY` from GitHub Actions secrets. Python and web checks also run on pull requests. The historical E1–E4 results document their original model and configuration separately.

| Run | Outcome |
| --- | --- |
| Local Gemini 3.5 Flash-Lite development run and 25% floor | 7 of 20 passed. Gate exited 0. |
| Same Gemini records and a deliberately stricter 100% floor | 7 of 20 passed. Gate exited 1 because 20 passes were required. |
| [GitHub Actions deliberate 100% floor](https://github.com/harshawardhanchitnis/Enterprise-AI/actions/runs/45007103189) | Gemini scored 5 of 20. All 20 scored answers are in the workflow artifact. The threshold check exited 1 because 20 passes were required. |
| [GitHub Actions normal-floor replay](https://github.com/harshawardhanchitnis/Enterprise-AI/actions/runs/45009542381) | The gate replayed those same 20 answers. The 5/20 score met the 5/20 floor and the workflow passed. |

Run **CI** manually on `main` with **Use a 100% floor to demonstrate a failed gate** enabled to capture the failure in GitHub Actions. Leave the input at its default for the normal floor. To check both thresholds against identical saved answers, enter the completed source run ID in **Optional completed run ID for checking the gate on its saved answers**. The replay verifies the source run and checks the artifact in a separate job. It makes no new model calls. Leave the run ID empty to score fresh answers.

## Deployment checks

For a separate MacBook, use the [clean-machine commands and evidence checklist](clean-machine-macos.md).

The check used new Docker volumes and the current working tree. Its first bootstrap indexed 2,379 passages, 4,438 graph nodes and 8,496 edges. The web proxy accepted a generated demo account and listed eight systems. Read-only calls through the deployed Data Sandbox returned 10 PetClinic owners, 3 CommerceOps sales-fact rows, 73,595 WideWorldImporters orders and 594 Cedarline sales-fact rows. The Change Desk refused an invalid or superseded approval and reused the same ticket on repeat. The monitoring check observed the API-down alert fire and clear after restart. Tempo returned an API trace containing both model and tool spans.

An explicit Power BI measure question in Chat returned a 91.21710526% Collection Rate for West Hills in May 2025. The generated SQL used the requested region and month boundaries, and the result matched a separate read-only query. The free-form Data page returned a rounded 91% for a paraphrase. The Data API returned 403 for a signed-in developer without the data role.

Grafana returned the six provisioned panels. A local test receiver decoded an authenticated Langfuse OTLP request with model and tool metadata. The bootstrap check used the rule-based guard configuration without downloading the optional classifier. Ingestion by a team-owned Langfuse project still needs its own run. These local checks cover the public and synthetic estate.
