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

On first visit, create your single-owner username and password. Later visits use the themed Petrio Quests login screen. The browser uses a secure, HttpOnly session cookie; it does not store an API key. Sign out from the **Records** tab. Passwords are salted and hashed with PBKDF2-SHA256, sessions expire after 30 days, and repeated failed logins trigger a temporary lockout.

The admin key remains in `.env` as `PQ_ADMIN_KEY` for trusted API administration and compatibility. Alfie and Petrio OS continue to use their separate scoped keys. Keep `.env` private and do not commit or share it.

### Network access

The default binding is `127.0.0.1:8090`, which is suitable for a local reverse proxy or Cloudflare Tunnel. Point the tunnel at `http://127.0.0.1:8090`.

If Alfie or Petrio OS runs in another container and needs direct LAN access, edit `.env` and set `PQ_BIND_IP=0.0.0.0`, then run `docker compose up -d`. Restrict port `8090` with your Proxmox / host firewall to trusted app containers. Use a trusted TLS reverse proxy or tunnel for public access. The browser UI requires its owner login; integrations use their scoped API keys. Keep API keys private and restrict direct network access to trusted services.

## Data, memory and backups

- SQLite database: `./data/quests.db` (bind-mounted outside the container).
- Backups: `./backups/` (separate bind mount).
- Container rebuilds, image updates and host restarts do not remove either directory.
- The server makes a SQLite-consistent backup at startup, then every 24 hours. It retains the newest seven backups plus four weekly snapshots.
- `./backup.sh` creates an immediate manual backup using SQLite's online backup API.
- `./update.sh` creates a backup before pulling and rebuilding.
- `./uninstall.sh` removes the container and locally built image but deliberately keeps `.env`, `data/` and `backups/`.

Tasks are archived rather than physically deleted. Their event history remains available. Task records include title, description (`notes`), date, status, XP/difficulty, recurrence metadata, creator/source, creation/completion timestamps and an optional Atlas `journal_ref`.

Daily quest templates are managed in **Records → Daily quest templates**. Choose a title, XP value and one or more weekdays. Petrio Quests generates separate dated quests for the next 31 days, using stable IDs so restarts and repeated syncs cannot create duplicates. Pausing a template stops future generation; existing quests and completion history remain. Editing a template affects future generated quests, not existing dated quests. Archiving a template also preserves existing quests.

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
| `POST` | `/api/sync` | Owner session or Admin sync key | Browser/game synchronisation |
| `GET` | `/api/auth/status` | None | First-run and login status |
| `POST` | `/api/auth/setup` | None, once only | Create the owner account |
| `POST` | `/api/auth/login` | None | Create an owner session |
| `POST` | `/api/auth/logout` | Owner session | End the browser session |
| `GET` | `/api/daily-templates` | Owner session | List routine templates |
| `POST` | `/api/daily-templates` | Owner session | Create a daily template |
| `PATCH` | `/api/daily-templates/{id}` | Owner session | Edit or pause a template |
| `DELETE` | `/api/daily-templates/{id}` | Owner session | Archive a template |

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
- The app is designed for one owner per self-hosted instance. It is not a hosted multi-tenant account system.
- Notifications and proactive reminders are intentionally deferred beyond V1.
