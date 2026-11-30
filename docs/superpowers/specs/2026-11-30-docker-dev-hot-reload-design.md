# Docker dev mode with hot reload

## Intent

The stack is only ever run in Docker. Today Docker runs the production build, so every code
change needs a rebuild. Developers need hot reload inside Docker for the frontend, the API and
the worker.

## Goals

- `docker-compose.yml` is the dev stack: code changes show up without a rebuild.
- `docker-compose.prod.yml` is the production stack (what `docker-compose.yml` is today).
- The app stays on `http://localhost/` through the edge nginx in both modes.

## Non-goals / anti-goals

- No native (non-Docker) dev workflow.
- No bind mounts of source: on Windows file events do not reach containers, and polling is slow.
- Dev settings must never leak into prod.

## Approaches

1. **Compose Watch (`develop.watch`)**, picked. Compose watches the host and syncs files into
   the container, where in-container watchers (uvicorn `--reload`, Vite) see normal file events.
   Dependency files trigger a rebuild.
2. Bind mounts plus polling. Rejected: slow and CPU-heavy on Windows.
3. Native `make dev` with only Redis in Docker. Rejected: the team runs everything in Docker.

## Design

- **Frontend Dockerfile** gains a `dev` stage running `bun dev --host 0.0.0.0`; the default
  (last) stage stays the nginx static server. Vite HMR goes through the edge nginx websocket.
- **API**: dev compose overrides the command with `uvicorn ... --reload`.
- **Worker**: `watch` action `sync+restart` on source changes.
- **Dependency changes** (`pyproject.toml`, `uv.lock`, `package.json`, `bun.lock`): `rebuild`.
- **Edge nginx** forwards `Upgrade`/`Connection` headers so websockets work (harmless in prod).
- **`docker-compose.prod.yml`** is a standalone full file, not an override of the dev file.
- **Makefile**: `make up` = `docker compose up --build --watch`; `make up-prod` uses the prod file.
- Docs (root/side `AGENTS.md`, README), CODEOWNERS, CI `changes` filter and Dependabot list the
  new file.

## Left to the builder

Exact watch paths and ignore lists, healthcheck for the dev frontend, Makefile target names
for `down`/`logs` in prod.
