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
exec eai serve --host 0.0.0.0 --port 8000
