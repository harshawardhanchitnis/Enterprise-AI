#!/bin/sh
# Fetch the public demo estate and build the index on first start, then serve the API.
set -e
cd /app
python scripts/fetch_demo_estate.py   # skips repositories already present
if [ ! -f data/index/manifest.json ] || [ "${EAI_REINDEX:-0}" = "1" ]; then
  eai ingest
fi
# Phase 2: the read-only sample database the data-sandbox tools query (PetClinic's public sample data)
if [ ! -f data/sandbox/petclinic.db ] || [ "${EAI_REINDEX:-0}" = "1" ]; then
  eai sandbox build
fi
exec eai serve --host 0.0.0.0 --port 8000
