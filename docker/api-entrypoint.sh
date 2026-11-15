#!/bin/sh
# Fetch the public demo estate and build the index on first start, then serve the API.
set -e
cd /app
python scripts/fetch_demo_estate.py   # skips repositories already present
if [ ! -f data/index/manifest.json ] || [ "${EAI_REINDEX:-0}" = "1" ]; then
  eai ingest
fi
# Phase 3: the guardrails' prompt-injection classifier (about 750 MB, once; EAI_GUARD_DOWNLOAD=0 skips it,
# and the guard then uses its rules only)
if [ "${EAI_GUARD_DOWNLOAD:-1}" = "1" ] && [ ! -f data/models/prompt-injection/onnx/model.onnx ]; then
  eai guard download || echo "Guard classifier not downloaded; the guard uses its rules only."
fi
# Phase 2: the read-only sample database the data-sandbox tools query (PetClinic's public sample data)
if [ ! -f data/sandbox/petclinic.db ] || [ "${EAI_REINDEX:-0}" = "1" ]; then
  eai sandbox build
fi
if [ ! -f data/sandbox/commerceops.db ] || [ "${EAI_REINDEX:-0}" = "1" ]; then
  eai sandbox build --system commerceops
fi
# Phase 4: the WideWorldImporters sample database is built on the host (it restores Microsoft's backup in a
# throwaway SQL Server container: `eai sandbox build --system wideworldimporters`) and copied in with
# `docker compose cp data/sandbox/wideworldimporters.db api:/app/data/sandbox/`. Without it, the data tools
# and verified data answers cover PetClinic only.
if [ ! -f data/sandbox/wideworldimporters.db ]; then
  echo "No WideWorldImporters sample database in data/sandbox: data answers cover PetClinic only."
fi
exec eai serve --host 0.0.0.0 --port 8000
