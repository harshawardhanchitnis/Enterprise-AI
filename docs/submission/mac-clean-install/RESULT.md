# Enterprise AI Assistant: clean-machine install on macOS

**Overall result: PASS.** All 7 items of the evidence checklist in `docs/clean-machine-macos.md` passed.

- **One documented workaround** was needed. The first `docker compose up` failed because Docker ran out of memory. Docker Desktop's memory limit was raised from 4 GB to 6 GB, and the same command was run again, which succeeded.
- **One upstream fault** occurred during the agent request. Gemini returned temporary 503 errors, the application's own retries absorbed them, and nothing was changed.
- **No project code was edited, committed or pushed.** `git status` in the clone was clean at the end.

Run date: 23 November 2026, 21:05 to 21:44 IST (UTC+5:30).

## Machine and versions

| Item | Value |
|---|---|
| Commit cloned | `c34a9637737fbb78e38f4d8e147d7ba3f5004844` on `main`, "Update the MacBook clean-install check for nine systems". `24a27bb` is an ancestor. |
| Repository | `https://github.com/harshawardhanchitnis/Enterprise-AI` (private). Cloned with `git clone --branch main` after `gh auth login` and `gh auth setup-git`. |
| macOS | 27.2.1 (build 26B131) |
| Chip / architecture | Apple M1 / arm64, 8 GB memory |
| Docker | Docker Desktop 4.100.1 (247138), engine 29.9.3, containerd image store |
| Compose | Docker Compose v5.7.1, run as the `docker compose` plugin |
| Docker resources | 8 CPUs. Memory started at the 4 GB default (VM reported 3.82 GiB) and was raised to 6.1 GiB (VM reported 5.86 GiB). Swap 1 GiB. Disk limit 460.4 GiB. |
| Other tools | git 2.54.0 (Apple Git-157), GitHub CLI 2.105.0 (Homebrew) |
| Compose project | `eai-mac-proof-20261123210512` (new, unique; fresh volumes) |
| Answer model | `gemini-3.5-flash-lite`, free-tier project (`EAI_LLM_PROVIDER=free`, chain `gemini:gemini-3.5-flash-lite` only). No other model or key was used. |
| Local models | Embeddings `BAAI/bge-small-en-v1.5`; prompt-injection classifier (ONNX) downloaded to `/app/data/models/prompt-injection/onnx` |

## Evidence checklist

| # | Checklist item | Result | Evidence |
|---|---|---|---|
| 1 | Commit SHA, date, macOS version and CPU architecture, Docker and Compose versions, and the local model tag | **PASS** | `environment.txt` plus the table above |
| 2 | First-start log, bootstrap/index counts, and classifier download or startup result | **PASS**, after the workaround | See below |
| 3 | Service listing with all four MCP services, API, web, Qdrant, PostgreSQL, Prometheus, Grafana and Tempo; one-time init exited 0 | **PASS** | See below |
| 4 | Nine visible systems and a working agent reply | **PASS** | See below |
| 5 | Grafana dashboard plus one successful request trace with model and tool spans and its trace ID | **PASS** | See below |
| 6 | Prometheus alert firing and cleared screenshots or JSON, with API health restored | **PASS** | See below |
| 7 | Brief result with pass/fail per item and any documented workaround | **PASS** | This file |

### Item 2: first start, bootstrap and classifier

- **Startup logs.** `startup.log` is the run that exited 0. The failed first attempt is kept as `startup-attempt1-failed.log`.
- **Bootstrap log (`bootstrap.log`):**
  - *Indexed 2440 passages, 4527 graph nodes and 8597 edges in 354.37s with BAAI/bge-small-en-v1.5*
  - By layer: data 889, code 818, doc 392, etl 172, bi 114, api 55
  - *Secrets redacted before indexing: none found*
- **Classifier:** downloaded (*Done: /app/data/models/prompt-injection/onnx*).
- **Demo users:** 3 seeded. Their passwords are stored only in the container and are not in the log.

### Item 3: service listing

`services.txt`, taken after the successful start, shows:
- **Healthy:** knowledge-search, knowledge-graph, data-sandbox, change-desk, api, qdrant, postgres.
- **Up:** web, prometheus, grafana, tempo.
- **Exited (0):** estate-init.

`api-health.json` is `{"status":"ok","version":"0.1.0"}`, and the web app returned HTTP 200.

### Item 4: nine systems and the agent reply

**Nine systems.** `nine-systems.png` shows Overview → "Systems in the estate · 9 systems":
- cedarline
- codegendbt (dbt Codegen)
- commerceops
- dagster
- petclinic
- saleswarehouse (Sales Warehouse)
- shopizer
- wideworldimporters
- wwiwiki (the WideWorldImporters wiki)

The page also shows 2,440 passages, 4,527 graph objects and the answering model gemini-3.5-flash-lite.

**Agent reply.** `agent-answer.png` and `agent-answer-2-full-reply.png` cover the Agent team request: PetClinic, "Which reporting view and Power BI fields could be affected if PetClinic changes owners.telephone?".
- **Outcome:** Finished in 291 s. The answer is VERIFIED ("checked by code and model"), with 7/7 claims cited and 5 sources cited.
- **Activity:** 3 model calls and 2 tool calls (`search`, then `impact`, which reached 18 objects).
- **Answer:** the reporting view `analytics.v_owner_contacts.telephone`. In Power BI (ClinicOperations), `Owner Contacts[telephone]`, the measure `[Owners Without Phone]`, and two Front Desk visuals: the "Owner call list" table and the "Owners without a phone number" card.

### Item 5: dashboard and trace

**Dashboard.** `grafana-dashboard.png` shows the "Enterprise AI operations" dashboard: API availability 1, request rate, HTTP errors, latency, model and tool outcomes, and model and tool latency.

**Trace.** `grafana-trace.png` shows trace ID **`e4335fec868b5e987eb7a52f9cd3eccd`**. The ID is also in `grafana-trace-id.txt`, and the full span list is in `grafana-trace-e4335fec….json`. It was found in Grafana Explore → Tempo with `{ resource.service.name = "enterprise-ai" }` over the last 15 minutes. The trace's spans:
- **`eai.http`:** POST `/api/agent`, status 200, 290.6 s.
- **`eai.tool`:** two spans in the same trace, `search` (10.27 s) and `impact` (1.65 s).
- **`eai.model`, successful:** `plan` (25.28 s), `answer` attempt 2 (2.26 s) and `verify` (12.44 s). Each has `gen_ai.request.model` and `gen_ai.response.model` equal to `gemini-3.5-flash-lite` and no error status. `grafana-trace-model-span.png` shows the full attributes of the verify span.
- **`eai.model`, failed:** three spans with `error.type=InternalServerError` (Gemini 503). See error 2.

### Item 6: alert firing and cleared

- **Before:** `up-before.json` shows `up{job="enterprise-ai"}` = 1.
- **API stopped:** `alert-firing.json` and `alert-firing.png` show `EnterpriseAIApiDown` in state **firing**, activeAt 2026-11-23T16:10:56Z, with labels instance `api:8000`, job `enterprise-ai`, severity warning.
- **After restart:** `up-after.json` shows `up` = 1 again, `alert-cleared.json` shows `{"alerts":[]}`, and `alert-cleared.png` shows the rule INACTIVE.
- **Health restored:** `api-health-after.json` is `{"status":"ok","version":"0.1.0"}`.
- **Script result:** section 3 exited 0 (`section3-run.log`).

## How long each stage took (IST)

| Stage | Start | End | Duration |
|---|---|---|---|
| Prerequisites: Docker Desktop and gh were missing at the first check; you installed them (gh with Homebrew) | about 20:52 | about 21:02 | about 10 min (manual) |
| GitHub sign-in (`gh auth login` by you, then `gh auth setup-git`) | about 21:02 | 21:04 | about 2 min (manual) |
| Clone (`git clone --branch main`) | 21:05:04 | 21:05:12 | 8 s |
| `.env` written by you in Terminal.app (hidden key prompt) | 21:05 | 21:08 | about 3 min (manual) |
| **Attempt 1** `docker compose up --build -d --wait` | 21:08:26 | 21:18:02 | 9 min 36 s, **exit 1** |
| Within attempt 1: image builds (runtime and web) | 21:08:26 | 21:09:56 | about 1 min 30 s |
| Within attempt 1: `estate-init` data fetch, indexing (354 s), classifier download, demo users | 21:10:23 | 21:17:18 | 6 min 55 s, exit 0 |
| Within attempt 1: MCP and API start; knowledge-search killed for memory, API exited 3 | 21:17:18 | 21:18:02 | 44 s |
| Workaround: stop the test stack, raise Docker memory to 6 GB, restart Docker | 21:18 | 21:21:31 | about 3.5 min (manual) |
| **Attempt 2**, the same command (index reused from the volume) | 21:21:31 | 21:22:15 | 44 s, **exit 0** |
| Sign-ins: web app (`ravi`) and Grafana first sign-in, both by you; browser pane widened | 21:22 | 21:30 | about 8 min (manual) |
| Nine-systems screenshot | | 21:31:03 | |
| Agent team request (PetClinic `owners.telephone`) | 21:31:25 | 21:36:16 | 291 s |
| Grafana trace search, trace and dashboard screenshots | 21:37 | 21:40:00 | about 3 min |
| Section 3: stop API, alert firing (detected 21:41:32), restart, alert cleared | 21:40:50 | 21:42:31 | 1 min 41 s, exit 0 |
| `docker compose -p eai-mac-proof-20261123210512 stop` | 21:43:59 | 21:44:05 | 6 s |
| **Total, clone to stop** | 21:05:04 | 21:44:05 | **about 39 min** |

## Errors and workarounds

### Error 1: out of memory on the first start (workaround applied)

**What happened.** On attempt 1, with Docker Desktop at its 4 GB default:
1. `knowledge-search` was killed: `exit=137 OOMKilled=true` at 21:17:55.
2. The API then could not reach it and exited with code 3: `RuntimeError: Client failed to connect: [Errno -2] Name or service not known` (FastMCP client in `AgentService.open`), followed by `ERROR: Application startup failed. Exiting.`
3. Compose reported `dependency failed to start: container eai-mac-proof-20261123210512-api-1 exited (3)`, and the web container never started.

The exact logs and container states are in `errors-attempt1.txt`, `startup-attempt1-failed.log` and `services-attempt1-failed.txt`. `api-health-attempt1-failed.json` is empty because curl failed with exit code 7.

**Workaround (documented in the doc), with only settings outside the code changed:**
1. Stopped only the test stack: `docker compose -p eai-mac-proof-20261123210512 stop`.
2. Raised Docker Desktop **Settings → Resources → Memory limit from 4 GB to 6.1 GiB**, then Apply & restart. Swap stayed at 1 GiB.
3. Reran the same `docker compose -p eai-mac-proof-20261123210512 up --build -d --wait`. It exited 0 in 44 s.

**Memory use after the fix.** With the stack running: api about 1.6 GiB, knowledge-search about 1.8 GiB, change-desk about 1.2 GiB, roughly 4.6 GiB in total. A 4 GB Docker VM is therefore too small for this stack.

### Error 2: Gemini 503 during the agent request (no action taken)

Three calls to `gemini-3.5-flash-lite` returned `InternalServerError 503`: the `impact_analyst` step (attempts 1 and 2) and the first `answer` attempt.

The application's own retry recovered. `answer` attempt 2 and `verify` succeeded, and the final answer is model-written and verified. The Impact Analyst's sub-report fell back to rule-based text, which the UI shows as "Report (rules (no free model could answer … 503 …))" in `agent-answer.png`.

This is a temporary capacity error at Google's end. No retry, model change or key change was made by hand.

### Note 3: demo password read by you, not by me

My attempt to read `ravi`'s password from the api container was blocked by the session's safety check (auto mode, "sensitive information"). You read it in a private Terminal.app window, as the doc says ("only in a private terminal"), and signed in yourself. You also did Grafana's first admin sign-in and chose the new password. This is not an install error.

## Observations (not failures)

- **Image names in `services.txt`.** The IMAGE column shows `sha256:…` for the project-built containers. Docker 29's containerd image store reports containers this way after a Docker Desktop restart. The image `enterprise-ai-capstone-runtime:latest` was built from this clone.
- **Exit codes after stopping.** `services-after-stop.txt` shows the MCP containers with exit 137 and qdrant with 143. These come from `docker compose stop` (SIGKILL after the 10 s stop timeout, SIGTERM for qdrant), and `OOMKilled=false` for all of them. The services do not shut down within Compose's 10-second default.
- **`estate-init` reran in section 3.** `docker compose start api` also started the one-shot `estate-init`, because the API depends on it. It exited 0 quickly because the index already existed.
- **Extra browser window.** Section 3's `open "$prom/alerts"` also opened Prometheus in the default macOS browser. The screenshots were taken in a separate browser pane.
- **Branch.** The repository's default branch is `phase1/completion`. The doc clones `--branch main`, so `main` was used.
- **401s on the dashboard.** The HTTP errors panel shows status 401 between 21:27 and 21:31. These are the web app's calls made before `ravi` signed in, which is expected.
- **Nine systems already in the doc.** At commit c34a963 the doc already lists nine systems with Dagster, so it was no longer out of date.

## How the steps were run

- Sections 1 to 3 of `docs/clean-machine-macos.md` were followed from the fresh clone in `~/eai-verification/enterprise-ai-clean`.
- The evidence folder sits outside the clone: `~/eai-verification/eai-mac-proof-20261123210512-evidence`.
- **`.env`:** written by you in Terminal.app with the doc's hidden-input block. I checked only its permission (`-rw-------`), its variable names and the non-secret values.
- **Section 3:** run exactly as written; a `diff` against the doc showed it identical. The only change is that the doc's "press Return" arrived through a pipe after `alert-firing.png` had been captured, instead of a person pressing Return.
- **Screenshots:** taken in a separate browser pane, with the viewport set to 1100×1000 or 1300×1180 and scaled to the pane, and saved as PNG. The trace span list in `grafana-trace-….json` was read from Tempo's API inside the Compose network, as a read-only cross-check of the Grafana view.

## Secrets check

- The Gemini key, `.env`, passwords, tokens and cookies are not in any evidence file or screenshot.
- The evidence was searched for the actual Gemini key value and for key, Bearer and session-cookie patterns: none found. The three demo passwords were also checked inside the container, and 0 of 3 were found. The values were never printed.

## Files in this folder

| File | What it is |
|---|---|
| `environment.txt` | Date, macOS, architecture, commit, Docker and Compose versions, answer model |
| `startup.log` | Successful `docker compose up --build -d --wait` (attempt 2) |
| `startup-attempt1-failed.log`, `services-attempt1-failed.txt`, `errors-attempt1.txt`, `api-health-attempt1-failed.json` | Error 1, kept as found |
| `services.txt` | `docker compose ps -a` after the successful start |
| `bootstrap.log` | `estate-init` logs: data fetch, index counts, classifier, demo users |
| `api-health.json`, `api-health-after.json` | API health before and after the alert test |
| `nine-systems.png` | Nine systems |
| `agent-answer.png`, `agent-answer-2-full-reply.png` | Agent team answer and tool activity |
| `grafana-dashboard.png` | Operations dashboard |
| `grafana-trace.png`, `grafana-trace-model-span.png`, `grafana-trace-search.png`, `grafana-trace-id.txt`, `grafana-trace-e4335fec868b5e987eb7a52f9cd3eccd.json` | The `/api/agent` trace |
| `up-before.json`, `alert-firing.json`, `alert-firing.png`, `up-after.json`, `alert-cleared.json`, `alert-cleared.png`, `section3-run.log` | Section 3 |
| `services-after-stop.txt` | Test stack after `docker compose -p … stop` |
