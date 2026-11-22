#!/bin/sh
# Team image start-up: link the prebuilt data into the state folder, create the demo logins on first start,
# then serve the API and the web app.
set -eu
cd /app

# /app/state is the volume (logins, chat history, memory, approvals). The models and sample databases come from
# the image, so they are linked in fresh on every start and a newer image brings newer data.
STATE="${EAI_DATA_DIR:-/app/state}"
mkdir -p "$STATE"
ln -sfn /app/data/models "$STATE/models"
ln -sfn /app/data/sandbox "$STATE/sandbox"

# Keys come from the teammate's own .env (env_file in compose, or docker run --env-file .env).
if [ -z "${OPENROUTER_API_KEY:-}" ] && [ -z "${GEMINI_API_KEY:-}" ]; then
  echo "No hosted model key found. Add your own free keys to .env and restart (see the setup guide)."
  echo "Without a key, pick a local Ollama model in the app, or answers are extracts from the sources."
fi

# Demo logins with new random passwords, made on this machine only and never printed. Existing users are kept.
if [ "${EAI_AUTH_REQUIRED:-1}" != "0" ]; then
  eai users seed-demo >/dev/null
  echo "Sign-in users: ravi (developer, data), dev (developer), asha (approver)."
  echo "Passwords: docker exec <container name> cat $STATE/demo-users.txt"
fi

echo "Enterprise AI Assistant: open http://localhost:${EAI_PORT:-8080} (the port you published)."
exec python /app/docker/team/serve.py
