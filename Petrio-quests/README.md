# Petrio Quests

Petrio Quests is a small self-hosted quest and routine companion. It keeps the existing pixel-art game and adds a shared SQLite-backed task API for Alfie, Petrio OS and Atlas. It runs as one Docker container and uses only Python's standard library at runtime.

## Install on a Linux host / Proxmox container

Requirements: Docker Engine, Docker Compose v2, Git, OpenSSL, curl and Python 3.

```bash
git clone https://github.com/Bitterhabit/Petrio-Quests.git
cd Petrio-Quests
./install.sh
```

The installer creates `.env` with three unique API keys, creates persistent data and backup directories, builds the container and waits for its health check. Open `http://127.0.0.1:8090` on the host (or through your configured reverse proxy / tunnel).

The admin key is in `.env` as `PQ_ADMIN_KEY`. Open the **Records** tab and enter it once to connect the game to the shared server. The browser stores this key in its local storage for subsequent syncs. Keep `.env` private and do not commit or share it.

### Network access

The default binding is `127.0.0.1:8090`, which is suitable for a local reverse proxy or Cloudflare Tunnel. Point the tunnel at `http://127.0.0.1:8090`.

If Alfie or Petrio OS runs in another container and needs direct LAN access, edit `.env` and set `PQ_BIND_IP=0.0.0.0`, then run `docker compose up -d`. Restrict port `8090` with your Proxmox / host firewall to trusted app containers. Do not expose the service directly to the public internet; use a trusted TLS reverse proxy or tunnel. API keys are required for all task and MCP endpoints.

## Data, memory and backups

- SQLite database: `./data/quests.db` (bind-mounted outside the container).
- Backups: `./backups/` (separate bind mount).
- Container rebuilds, image updates and host restarts do not remove either directory.
- The server makes a SQLite-consistent backup at startup, then every 24 hours. It retains the newest seven backups plus four weekly snapshots.
- `./backup.sh` creates an immediate manual backup using SQLite's online backup API.
- `./update.sh` creates a backup before pulling and rebuilding.
- `./uninstall.sh` removes the container and locally built image but deliberately keeps `.env`, `data/` and `backups/`.

Tasks are archived rather than physically deleted. Their event history remains available. Task records include title, description (`notes`), date, status, XP/difficulty, recurrence metadata, creator/source, creation/completion timestamps and an optional Atlas `journal_ref`. Recurrence is stored as task metadata; automatic routine scheduling is a later feature, not part of this first deployment.

The database automatically upgrades older Petrio Quests SQLite schemas in place. The startup process takes a pre-migration backup when a database already exists. Never delete `data/` when updating or reinstalling.

## Updates and maintenance

```bash
./update.sh
# or inspect the service
docker compose ps
docker compose logs -f petrio-quests
# make an immediate backup
./backup.sh
```

To restore, stop the service, preserve the current database, replace `data/quests.db` with a selected backup, then start the service again:

```bash
docker compose down
cp data/quests.db data/quests.db.before-restore
cp backups/quests-YYYYMMDD-HHMMSS.sqlite3 data/quests.db
docker compose up -d
```

The installer sets the container UID/GID to the installing host user (or 10001 when run as root). If you restore data manually, make sure `data/` and `backups/` are owned by the UID/GID configured in `.env`.

## API keys and permissions

| Key | Permissions | Intended caller |
|---|---|---|
| `PQ_ADMIN_KEY` | Read, write and browser sync | Petrio Quests web app / administrator |
| `PQ_AI_KEY` | Read and write tasks | Alfie |
| `PQ_READ_KEY` | Read only | Petrio OS dashboard |

Send keys with `Authorization: Bearer <key>`. The health endpoint is public; task data and MCP calls are not.

## HTTP API

All dates use `YYYY-MM-DD`. Difficulty is `easy` (10 XP), `normal` (20 XP) or `epic` (30 XP). `notes` is the task description. `recurrence` is optional metadata such as `daily`, `weekly` or `weekdays`. `journal_ref` is an optional Atlas entry reference.

| Method | Path | Permission | Purpose |
|---|---|---|---|
| `GET` | `/api/health` | None | Health check |
| `GET` | `/api/summary` | Read | Progress, streak, today's quests and last 14 days |
| `GET` | `/api/tasks` | Read | List tasks; filters: `date`, `from`, `to`, `status=open\|done` |
| `POST` | `/api/tasks` | Write | Create a task |
| `POST` | `/api/tasks/bulk` | Write | Create 1–50 tasks |
| `GET` | `/api/tasks/{id}/history` | Read | Read retained task event history |
| `PATCH` | `/api/tasks/{id}` | Write | Edit or complete a task |
| `DELETE` | `/api/tasks/{id}` | Write | Archive a task; does not erase its record |
| `GET` | `/api/ai/tools` | Read | JSON tool manifest for AI harnesses |
| `POST` | `/api/sync` | Admin sync | Browser/game synchronisation |

Example: Alfie creates a task:

```bash
curl -X POST http://127.0.0.1:8090/api/tasks \
  -H "Authorization: Bearer $PQ_AI_KEY" \
  -H "Content-Type: application/json" \
  -d '{"title":"Book the appointment","difficulty":"normal","date":"2026-12-09","source":"alfie","journal_ref":"atlas:2026-12-08"}'
```

Example: Petrio OS reads progress:

```bash
curl -H "Authorization: Bearer $PQ_READ_KEY" \
  http://127.0.0.1:8090/api/summary
```

The browser game checks for server changes every eight seconds. Existing browser quests, XP awards and avatar state are merged during first connection. On first sync, pre-existing local task copies are treated as migration candidates and do not overwrite an existing server record with a fabricated newer timestamp. An empty server response is not allowed to wipe non-empty local progress. While connected to the shared server, the in-game full-reset control is disabled; task deletion is an archive operation.

## MCP integration

The server provides MCP over HTTP at `/mcp` using `PQ_AI_KEY`. It exposes `create_quest`, `create_quests`, `list_quests`, `update_quest`, `complete_quest`, `delete_quest` and `get_progress`.

Example Claude Code configuration:

```bash
claude mcp add --transport http petrio-quests http://127.0.0.1:8090/mcp \
  --header "Authorization: Bearer $PQ_AI_KEY"
```

For an MCP client that launches a local process, use `mcp/mcp_stdio.py` and set `PQ_URL` and `PQ_KEY` in its environment. The bridge uses only Python's standard library.

## Tests

Run the full isolated test suite (it starts its own temporary server and database):

```bash
python3 tests/run.py
```

The runner verifies API permissions, task lifecycle and event history, recurrence and Atlas references, reset protection, MCP HTTP/stdio tools, static file serving, path traversal protection, old-schema SQLite migration and startup backups.

## Notes

- The app's 3D hero loads Three.js from jsDelivr and Google Fonts from Google Fonts; the core quest interface and API do not require those resources.
- The API currently supports one self-hosted instance with static bearer keys. There is no OAuth or hosted multi-tenant account system.
