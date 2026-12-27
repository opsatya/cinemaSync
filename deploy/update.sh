#!/usr/bin/env bash
# Pull the latest code and redeploy with zero manual steps.
# Usage (on the server, from the repo folder):  ./deploy/update.sh
set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> Pulling latest code"
git pull --ff-only

echo "==> Building and restarting containers"
docker compose up -d --build --remove-orphans

echo "==> Waiting for the app to become healthy"
for i in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${HTTP_PORT:-8080}/api/health" >/dev/null 2>&1; then
    echo "==> Healthy:"; curl -s "http://127.0.0.1:${HTTP_PORT:-8080}/api/health"; echo
    docker image prune -f >/dev/null
    exit 0
  fi
  sleep 3
done

echo "!! App did not become healthy. Recent backend logs:"
docker compose logs --tail 50 backend
exit 1
