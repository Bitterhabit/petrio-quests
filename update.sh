#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$(realpath "$0")")"
command -v git >/dev/null 2>&1 || { echo "Git is required to update this checkout." >&2; exit 1; }
if [[ ! -d .git ]]; then echo "Run update.sh from the cloned Petrio Quests repository." >&2; exit 1; fi
./backup.sh
git pull --ff-only
docker compose up -d --build
port="$(grep -E '^PQ_HTTP_PORT=' .env | tail -n1 | cut -d= -f2- || true)"
port="${port:-8090}"
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${port}/api/health" >/dev/null; then
    echo "Petrio Quests updated and healthy. Data remains in ./data."
    exit 0
  fi
  sleep 2
done
echo "Update did not become healthy; inspect: docker compose logs --tail=100" >&2
exit 1
