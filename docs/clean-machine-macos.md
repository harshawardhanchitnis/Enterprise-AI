# Clean-machine verification on macOS

Use a Mac that has never run this project. Install Git, the [GitHub CLI](https://cli.github.com/) and [Docker Desktop with Compose](https://docs.docker.com/desktop/setup/install/mac-install/). Launch Docker Desktop before starting. Use a Gemini API key from a free-tier project with billing disabled. Enter it only in the private terminal prompt below.

The repository is private, so sign in to GitHub once before cloning: run `gh auth login` (GitHub.com, HTTPS, log in with a web browser), then `gh auth setup-git` so `git clone` uses that sign-in. Before starting, set Docker Desktop's memory limit to at least 6 GB (Settings > Resources). The running stack uses about 4.6 GB, and at the 4 GB default `knowledge-search` is killed for memory (exit 137). On a Mac with 8 GB of memory, close other apps during the run. The first clean install passed on 23 November 2026; see [its result](deployment.md#clean-install-on-a-macbook-23-november-2026).

## 1. Start from a fresh clone

Run these commands in one Terminal session. If any command fails, save the error before diagnosing it. Choose a new Compose project name if running this again. The named project keeps the test isolated from other stacks.

```sh
docker info >/dev/null
docker compose version

mkdir -p ~/eai-verification
cd ~/eai-verification
git clone --branch main https://github.com/harshawardhanchitnis/Enterprise-AI.git enterprise-ai-clean
cd enterprise-ai-clean
export REVIEW_PROJECT="eai-mac-proof-$(date +%Y%m%d%H%M%S)"
export REVIEW_EVIDENCE="$PWD/../${REVIEW_PROJECT}-evidence"
mkdir -p "$REVIEW_EVIDENCE"
{
  date -u '+%Y-%m-%dT%H:%M:%SZ'
  sw_vers
  uname -m
  git rev-parse HEAD
  docker version --format 'Docker engine {{.Server.Version}}'
  docker compose version
  printf 'Answer model: gemini-3.5-flash-lite (free-tier project)\n'
} >"$REVIEW_EVIDENCE/environment.txt"

git check-ignore .env
(
  umask 077
  printf 'Paste the free-tier Gemini key (input hidden), then press Return: '
  read -r -s review_gemini_key
  printf '\n'
  if [ -z "$review_gemini_key" ]; then exit 1; fi
  {
    printf '%s\n' 'EAI_LLM_PROVIDER=free' 'EAI_LLM_CHAIN=gemini:gemini-3.5-flash-lite'
    printf '%s\n' 'GEMINI_FREE_TIER_CONFIRMED=yes' 'EAI_GUARD_DOWNLOAD=1'
    printf 'GEMINI_API_KEY=%s\n' "$review_gemini_key"
  } >.env
)

docker compose -p "$REVIEW_PROJECT" up --build -d --wait >"$REVIEW_EVIDENCE/startup.log" 2>&1
docker compose -p "$REVIEW_PROJECT" ps -a | tee "$REVIEW_EVIDENCE/services.txt"
docker compose -p "$REVIEW_PROJECT" logs --no-color estate-init >"$REVIEW_EVIDENCE/bootstrap.log"
curl -fsS http://127.0.0.1:8000/api/health | tee "$REVIEW_EVIDENCE/api-health.json"
```

The startup command should exit zero. Wait for `estate-init` to show exit code 0. Verify that all four MCP containers are healthy and the API and web app respond. Check the bootstrap log for a completed index and the classifier download outcome. On the new Mac, any download or image incompatibility is part of the test result.

## 2. Capture the systems and one real request trace

Open [the web app](http://127.0.0.1:8080/) and [the Grafana dashboard](http://127.0.0.1:3000/d/enterprise-ai). For a brand-new local Grafana volume, sign in with its default administrator account and change the initial password when prompted. Retrieve the demo sign-in only in a private terminal:

```sh
docker compose -p "$REVIEW_PROJECT" exec api cat /app/data/demo-users.txt
```

1. Sign in as `ravi`. Open **Overview** or **Ask**, expose the nine-system list and capture `nine-systems.png`. The expected systems are Cedarline, CommerceOps, PetClinic, WideWorldImporters, Shopizer, Sales Warehouse, dbt Codegen, the WideWorldImporters wiki and Dagster (added on 23 November 2026).
2. In **Agent team** select PetClinic and ask “Which reporting view and Power BI fields could be affected if PetClinic changes `owners.telephone`?” Wait for the complete answer and save a screenshot of its tool activity.
3. In Grafana, open **Explore**, choose the **Tempo** data source and search the last 15 minutes for `{ resource.service.name = "enterprise-ai" }`. Open the recent request with `http.route` set to `/api/agent`. Record its trace ID and capture `grafana-trace.png` showing `eai.http`, `eai.model` and `eai.tool` in the **same trace**. Inspect the model span for the requested model and a successful outcome. A span for a failed attempt does not prove the model answered. Also capture the operations dashboard.

## 3. Fire and restore the alert

These commands poll the Prometheus API rather than guessing how long evaluation takes. The trap restarts the API if the polling block is interrupted.

```sh
(
  set -e
  prom=http://127.0.0.1:9090
  curl -fsS --get --data-urlencode 'query=up{job="enterprise-ai"}' "$prom/api/v1/query" >"$REVIEW_EVIDENCE/up-before.json"
  grep -Eq ',"1"\]' "$REVIEW_EVIDENCE/up-before.json"
  trap 'docker compose -p "$REVIEW_PROJECT" start api >/dev/null 2>&1 || true' EXIT
  docker compose -p "$REVIEW_PROJECT" stop api
  for attempt in $(seq 1 35); do
    curl -fsS "$prom/api/v1/alerts" >"$REVIEW_EVIDENCE/alert-firing.json"
    if grep -q 'EnterpriseAIApiDown' "$REVIEW_EVIDENCE/alert-firing.json" &&
       grep -Eq '"state"[[:space:]]*:[[:space:]]*"firing"' "$REVIEW_EVIDENCE/alert-firing.json"; then break; fi
    sleep 2
  done
  grep -q 'EnterpriseAIApiDown' "$REVIEW_EVIDENCE/alert-firing.json"
  grep -Eq '"state"[[:space:]]*:[[:space:]]*"firing"' "$REVIEW_EVIDENCE/alert-firing.json"
  open "$prom/alerts"
  printf 'Capture the firing alert screenshot, then press Return. '
  read -r review_ready
  docker compose -p "$REVIEW_PROJECT" start api
  for attempt in $(seq 1 45); do
    curl -fsS --get --data-urlencode 'query=up{job="enterprise-ai"}' "$prom/api/v1/query" >"$REVIEW_EVIDENCE/up-after.json"
    curl -fsS "$prom/api/v1/alerts" >"$REVIEW_EVIDENCE/alert-cleared.json"
    if grep -Eq ',"1"\]' "$REVIEW_EVIDENCE/up-after.json" &&
       ! grep -q 'EnterpriseAIApiDown' "$REVIEW_EVIDENCE/alert-cleared.json"; then break; fi
    sleep 2
  done
  grep -Eq ',"1"\]' "$REVIEW_EVIDENCE/up-after.json"
  ! grep -q 'EnterpriseAIApiDown' "$REVIEW_EVIDENCE/alert-cleared.json"
  curl -fsS http://127.0.0.1:8000/api/health >"$REVIEW_EVIDENCE/api-health-after.json"
)
```

Refresh Prometheus Alerts and capture the cleared state. When finished, run `docker compose -p "$REVIEW_PROJECT" stop` and keep the evidence folder. Share only reviewed logs and screenshots. Keep passwords, tokens, cookies and `.env` out of the packet.

## Evidence checklist

- [ ] Commit SHA, date, macOS version and CPU architecture, Docker and Compose versions, and the local model tag.
- [ ] First-start log, bootstrap/index counts, and classifier download or startup result.
- [ ] Service listing with all four MCP services, API, web, Qdrant, PostgreSQL, Prometheus, Grafana and Tempo; one-time init exited 0.
- [ ] Nine visible systems and a working agent reply.
- [ ] Grafana dashboard plus one successful request trace with model and tool spans and its trace ID.
- [ ] Prometheus alert firing and cleared screenshots or JSON, with API health restored.
- [ ] Brief result with pass/fail per item and any documented workaround.
