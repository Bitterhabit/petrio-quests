#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$(realpath "$0")")"
command -v docker >/dev/null 2>&1 || { echo "Docker is required." >&2; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "Python 3 is required for backup retention." >&2; exit 1; }
mkdir -p backups
stamp="$(date -u +%Y%m%d-%H%M%S)"
name="quests-${stamp}.sqlite3"
# SQLite's online backup API produces a consistent snapshot, including WAL data.
backup_cmd='import os,sqlite3,sys; path="/data/quests.db"; os.path.exists(path) or sys.exit(2); src=sqlite3.connect(path); dst=sqlite3.connect("/backups/"+os.environ["PQ_BACKUP_NAME"]); src.backup(dst); dst.close(); src.close()'
if [[ -n "$(docker compose ps --status running -q petrio-quests)" ]]; then
  docker compose exec -T -e PQ_BACKUP_NAME="$name" petrio-quests python -c "$backup_cmd" </dev/null
else
  docker compose run --rm -T --no-deps -e PQ_BACKUP_NAME="$name" petrio-quests python -c "$backup_cmd" </dev/null
fi
echo "Backup created: $(pwd)/backups/${name}"
# Retain one latest snapshot for each of the newest seven days and four older weeks.
python3 - "$PWD/backups" <<'PYCODE'
import datetime, pathlib, re, sys
folder=pathlib.Path(sys.argv[1])
files=sorted((p for p in folder.glob('quests-*.sqlite3') if re.match(r'quests-\d{8}-',p.name)), key=lambda p:p.name, reverse=True)
daily={}; parsed={}
for p in files:
    m=re.match(r'quests-(\d{8})-\d{6}(?:-\d+)?\.sqlite3$',p.name)
    if not m: continue
    d=datetime.datetime.strptime(m.group(1), '%Y%m%d').date()
    parsed[p]=d; daily.setdefault(d,p)
keep_days=set(sorted(daily, reverse=True)[:7])
keep={daily[d] for d in keep_days}
weekly={}
for p,d in parsed.items():
    if d not in keep_days:
        iso=d.isocalendar(); weekly.setdefault((iso.year,iso.week),p)
for key in sorted(weekly, reverse=True)[:4]: keep.add(weekly[key])
for p in files:
    if p not in keep: p.unlink()
# Preserve four recent pre-migration safety snapshots independently.
old=sorted(folder.glob('quests-pre-migration-*.sqlite3'), key=lambda p:p.name, reverse=True)
for p in old[4:]: p.unlink()
PYCODE
