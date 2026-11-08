#!/bin/sh
# Fetch the public demo estate and build the index on first start, then serve the API.
set -e
cd /app
python scripts/fetch_demo_estate.py   # skips repositories already present
if [ ! -f data/index/manifest.json ] || [ "${EAI_REINDEX:-0}" = "1" ]; then
  eai ingest
fi
exec eai serve --host 0.0.0.0 --port 8000
