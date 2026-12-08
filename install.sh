#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$(realpath "$0")")"

command -v docker >/dev/null 2>&1 || { echo "Docker is required. Install Docker Engine first." >&2; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "Python 3 is required for backup retention." >&2; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "Docker Compose v2 is required (docker compose)." >&2; exit 1; }
command -v openssl >/dev/null 2>&1 || { echo "OpenSSL is required to generate API keys." >&2; exit 1; }
command -v curl >/dev/null 2>&1 || { echo "curl is required for the startup health check." >&2; exit 1; }

if [[ ! -f .env ]]; then
  cp .env.example .env
  echo "Created .env from the example configuration."
else
  echo "Using existing .env; non-empty keys and settings will be preserved."
fi
chmod 600 .env

# Ensure each access role has its own strong key, including an existing blank .env.
for key in PQ_ADMIN_KEY PQ_AI_KEY PQ_READ_KEY; do
  current="$(grep "^${key}=" .env | tail -n1 | cut -d= -f2- || true)"
  if [[ -z "$current" ]]; then
    value="$(openssl rand -hex 32)"
    if grep -q "^${key}=" .env; then
      sed -i "s|^${key}=.*|${key}=${value}|" .env
    else
      echo "${key}=${value}" >> .env
    fi
  fi
done

runtime_uid="$(id -u)"; runtime_gid="$(id -g)"
if [[ "$runtime_uid" == "0" ]]; then runtime_uid=10001; runtime_gid=10001; fi
for pair in "PQ_UID=$runtime_uid" "PQ_GID=$runtime_gid"; do
  key="${pair%%=*}"; value="${pair#*=}"
  if grep -q "^${key}=" .env; then
    current="$(grep "^${key}=" .env | tail -n1 | cut -d= -f2-)"
    if [[ -z "$current" || "$current" == "10001" ]]; then sed -i "s|^${key}=.*|${key}=${value}|" .env; fi
  else
    echo "$pair" >> .env
  fi
done
runtime_uid="$(grep '^PQ_UID=' .env | tail -n1 | cut -d= -f2-)"
runtime_gid="$(grep '^PQ_GID=' .env | tail -n1 | cut -d= -f2-)"

mkdir -p data backups
# Match the container UID/GID to the installing user (or 10001 when installed as root).
if [[ "$(id -u)" == "0" ]]; then chown -R "$runtime_uid:$runtime_gid" data backups; fi

echo "Building and starting Petrio Quests..."
docker compose up -d --build

port="$(grep -E '^PQ_HTTP_PORT=' .env | tail -n1 | cut -d= -f2- || true)"
port="${port:-8090}"
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${port}/api/health" >/dev/null; then
    echo "Petrio Quests is healthy at http://127.0.0.1:${port}"
    echo "Admin key: see PQ_ADMIN_KEY in .env (do not share it)."
    echo "Task database: $(pwd)/data/quests.db"
    echo "Backups: $(pwd)/backups"
    exit 0
  fi
  sleep 2
done

echo "Container did not become healthy. Recent logs:" >&2
docker compose logs --tail=100 petrio-quests >&2
exit 1
