#!/bin/sh
# Prepare one shared index before the services that read it start.
set -eu
cd /app
python scripts/install_datasets.py --fetch
test -f "Sample Data/Cedarline.sqlite"
python - <<'PY'
import os
import secrets

from eai.config import load_settings
from eai.control import ApprovalSigner

settings = load_settings()
ApprovalSigner.from_key_file(settings.agents.approval_key)
path = settings.data_dir / "mcp-service.key"
try:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    if not path.read_text(encoding="utf-8").strip():
        raise
else:
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(secrets.token_urlsafe(32))
PY
if [ ! -f data/index/manifest.json ] || [ "${EAI_REINDEX:-0}" = "1" ]; then
  eai ingest
fi
if [ "${EAI_GUARD_DOWNLOAD:-1}" = "1" ] && [ ! -f data/models/prompt-injection/onnx/model.onnx ]; then
  eai guard download || echo "Guard classifier unavailable. Rule-based guardrails are active."
fi
if [ "${EAI_AUTH_REQUIRED:-1}" != "0" ]; then
  eai users seed-demo
fi
