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
COPY datasets ./datasets
COPY ["Sample Data", "./Sample Data/"]
COPY scripts ./scripts
COPY eval ./eval
COPY docker/api-entrypoint.sh /usr/local/bin/api-entrypoint.sh
# strip Windows line endings in case the file was checked out on Windows, then make it executable
RUN sed -i 's/\r$//' /usr/local/bin/api-entrypoint.sh && chmod +x /usr/local/bin/api-entrypoint.sh

ENV PYTHONUNBUFFERED=1
# The project folder (config, prompts, demo estate) when the package is installed rather than run from source
ENV EAI_HOME=/app
EXPOSE 8000
ENTRYPOINT ["api-entrypoint.sh"]
