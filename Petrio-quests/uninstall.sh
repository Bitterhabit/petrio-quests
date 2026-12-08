#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$(realpath "$0")")"
echo "This removes the Petrio Quests container and image, but keeps ./data, ./backups and .env."
read -r -p "Continue? [y/N] " answer
[[ "$answer" == "y" || "$answer" == "Y" ]] || exit 0
docker compose down --rmi local
echo "Application removed. Persistent data and keys were kept."
