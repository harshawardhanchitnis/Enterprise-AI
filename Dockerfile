# API image: FastAPI + retrieval + graph. Models (ONNX, CPU) download into the data volume on first ingest.
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[ml,postgres,powerbi]"

COPY config ./config
COPY prompts ./prompts
COPY demo-estate ./demo-estate
COPY scripts ./scripts
COPY eval ./eval
COPY docker/api-entrypoint.sh /usr/local/bin/api-entrypoint.sh
RUN chmod +x /usr/local/bin/api-entrypoint.sh

ENV PYTHONUNBUFFERED=1
EXPOSE 8000
ENTRYPOINT ["api-entrypoint.sh"]
