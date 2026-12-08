# Petrio Quests

A lightweight, standalone quest and routine companion for the Petrio ecosystem.

## Current app

The original single-page application is preserved in `index.html`. It includes daily quests, difficulty levels, XP and progression, streak bonuses, gold and rewards, quest history, and a customisable voxel hero.

## Lightweight API foundation

A dependency-free Node.js API is now included:

- `GET /api/v1/health` — service health.
- `GET /api/v1/quests?from=YYYY-MM-DD&to=YYYY-MM-DD` — list quests, optionally filtered by date.
- `POST /api/v1/quests` — create a quest.
- `PATCH /api/v1/quests/:id` — update a quest, including its status.
- `DELETE /api/v1/quests/:id` — delete a quest.

Quest status is `pending`, `active`, or `completed`. This supports Alfie proposing larger commitments for approval without making the quest model complicated. Each quest can also record its source and an optional Atlas journal reference.

The API uses only Node.js built-ins (Node 20+), persists to a small JSON file, and has no database or third-party runtime dependencies.

### Run the API

```bash
npm start
```

By default it listens on `127.0.0.1:8782` and stores data in `./data/quests.json`.

Configuration:
- `QUESTS_HOST` — bind address (default `127.0.0.1`).
- `QUESTS_PORT` — port (default `8782`).
- `QUESTS_DATA_DIR` — persistent data directory (default `./data`).
- `QUESTS_API_TOKEN` — optional bearer token for API requests.

Keep the API bound to localhost unless you have configured authentication and a trusted network boundary. Do not expose an unauthenticated API to your LAN or the internet.

### Tests

```bash
npm test
```

## Current storage and integration status

The existing browser app still stores quest and avatar state in browser `localStorage`. It is not yet connected to the new API, Alfie, or Petrio OS. The API is the first foundation step; the next step is a careful adapter/migration that preserves existing browser data and game behaviour.

## Direction

Keep this project deliberately focused:

1. Preserve the existing game and its progression.
2. Connect the interface to the small shared quest API.
3. Let Alfie create straightforward tasks, while asking for approval before introducing larger goals or routine changes.
4. Add only the recurring-task and routine behaviour needed for reliable day-to-day use.
5. Connect Atlas journal references when useful.

Avoid turning Quests into a general-purpose project manager or an overloaded dashboard.

## Development

Open `index.html` in a modern browser to run the current standalone app. The API runs separately with `npm start`; no frontend build step is currently required.
