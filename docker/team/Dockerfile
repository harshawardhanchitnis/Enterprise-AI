# Team image: the whole Enterprise AI Assistant in one container, ready to run.
#
# Everything a teammate would otherwise install is done here at build time: the web app is built, the public
# source projects are fetched at their pinned commits, the sample databases are installed, and the search index,
# graph and embedding models are built into /app/data. No API keys or users are baked in: keys come from the
# teammate's own .env at run time, and demo logins with new random passwords are created on first start.
#
#   docker build -f docker/team/Dockerfile -t enterprise-ai-team .
#   docker run -d --name enterprise-ai -p 127.0.0.1:8080:8080 --env-file .env -v eai-state:/app/state enterprise-ai-team
#
# (docker/team/compose.yaml does the same with one command.)
#
# The production-style stack (separate MCP containers, Qdrant, PostgreSQL, Prometheus, Grafana, Tempo) is the
# root docker-compose.yml. This image is the quick way to use and demo the assistant.

# --- the web app ----------------------------------------------------------------------------------------------
FROM node:22-alpine AS web
WORKDIR /web
ENV NG_CLI_ANALYTICS=false
COPY apps/web/package.json apps/web/package-lock.json apps/web/.npmrc ./
RUN npm ci --no-audit --no-fund
COPY apps/web/ ./
RUN npm run build

# --- the API, the data and the index ----------------------------------------------------------------------------
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
WORKDIR /app

COPY pyproject.toml README.md ./
# The libraries are installed first, against an empty package, so they sit in their own layer that only changes
# when pyproject.toml does. A code change then rebuilds (and an update downloads) only the layers after this one.
# Downloads are kept in a build cache and retried, so a slow network does not fail the build.
RUN --mount=type=cache,target=/root/.cache/pip \
    mkdir -p src/eai && touch src/eai/__init__.py \
 && pip install --retries 10 --timeout 120 ".[ml,powerbi]" \
 && rm -rf src build
COPY src ./src
RUN pip install --no-deps --no-cache-dir --force-reinstall . && rm -rf build

COPY config ./config
COPY prompts ./prompts
COPY demo-estate ./demo-estate
COPY datasets ./datasets
COPY ["Sample Data", "./Sample Data/"]
COPY scripts ./scripts
COPY eval ./eval

ENV PYTHONUNBUFFERED=1 \
    EAI_HOME=/app

# Fetch the public projects, install the sample databases and build the index. The two small ONNX models
# (embedding, reranker) download into data/models here, so the running container needs no downloads:
# ingest fetches the embedding model, and the reranker is loaded once (and used on one pair) to fetch it.
# Optional: --build-arg INCLUDE_GUARD=1 also bakes in the 750 MB prompt-injection classifier; without it the
# guardrails use their code rules.
ARG INCLUDE_GUARD=0
RUN python scripts/fetch_demo_estate.py \
 && python scripts/install_datasets.py \
 && eai ingest \
 && python -c "from eai.config import load_settings; from eai.retrieval.rerank import make_reranker; s = load_settings(); r = s.retrieval; m = make_reranker(r.reranker, r.rerank_model, s.data_dir / 'models'); assert m is not None and len(m.scores('order status', ['the order status changes'])) == 1" \
 && if [ "$INCLUDE_GUARD" = "1" ]; then eai guard download; fi \
 && rm -f data/*.key data/users.db data/demo-users.txt \
 && test -f data/index/manifest.json

# The project config keeps logins, approvals, memory and checkpoints under data/. The image uses a copy that
# keeps them in /app/state instead, so they persist in the volume; the build stops if any path was missed.
RUN sed -e 's#sqlite:///data/checkpoints.db#sqlite:////app/state/checkpoints.db#' \
        -e 's#sqlite:///data/memory.db#sqlite:////app/state/memory.db#' \
        -e 's#change_desk: data/change_desk.db#change_desk: /app/state/change_desk.db#' \
        -e 's#control_db: data/control.db#control_db: /app/state/control.db#' \
        -e 's#approval_key: data/approval.key#approval_key: /app/state/approval.key#' \
        -e 's#users_db: data/users.db#users_db: /app/state/users.db#' \
        -e 's#key: data/auth.key#key: /app/state/auth.key#' \
        config/settings.yaml > config/team-settings.yaml \
 && test "$(grep -c '/app/state/' config/team-settings.yaml)" = 7 \
 && ! grep -E '(sqlite:///|: )data/[a-z_]+\.(db|key)' config/team-settings.yaml | grep -v graph.db

COPY --from=web /web/dist /app/web
COPY docker/team/serve.py /app/docker/team/serve.py
COPY docker/team/entrypoint.sh /usr/local/bin/team-entrypoint.sh
# strip Windows line endings in case the file was checked out on Windows, then make it executable
RUN sed -i 's/\r$//' /usr/local/bin/team-entrypoint.sh && chmod +x /usr/local/bin/team-entrypoint.sh

# Run time: models are already in the image, and the web app is served by the same process as the API.
# The prebuilt data (/app/data: index, graph, models, sample databases, public projects) stays in the image, so
# a new image brings a new index. What people create (logins, sessions, chat history, memory, approvals,
# checkpoints) goes to /app/state, the volume that survives restarts and image updates.
ENV HF_HUB_OFFLINE=1 \
    EAI_WEB_DIST=/app/web \
    EAI_PORT=8080 \
    EAI_CONFIG=/app/config/team-settings.yaml \
    EAI_DATA_DIR=/app/state \
    EAI_INDEX_DIR=/app/data/index \
    DATABASE_URL=sqlite:////app/data/graph.db
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=4s --start-period=60s --retries=12 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=3)"
ENTRYPOINT ["team-entrypoint.sh"]

LABEL org.opencontainers.image.title="Enterprise AI Assistant (team image)" \
      org.opencontainers.image.description="API, web app, sample datasets and a prebuilt index in one container. Bring your own free API keys." \
      org.opencontainers.image.source="https://github.com/harshawardhanchitnis/Enterprise-AI"
