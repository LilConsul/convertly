# Docker dev mode with hot reload: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `docker-compose.yml` runs the stack with hot reload; `docker-compose.prod.yml` runs today's production stack.

**Architecture:** Compose Watch (`develop.watch`) syncs host files into containers, where uvicorn `--reload` and Vite pick them up; the worker is restarted on sync. Dependency files trigger a rebuild. The edge nginx stays in front in both modes and gains websocket forwarding for Vite HMR.

**Tech Stack:** Docker Compose v5 (`develop.watch`), nginx, Vite, uvicorn (from `fastapi[standard]`, includes watchfiles), uv, Bun.

**Spec:** `docs/superpowers/specs/2026-11-30-docker-dev-hot-reload-design.md`

## Global Constraints

- Only `nginx` is published (port 80) in both files; the app is on `http://localhost/`.
- No bind mounts of source code.
- `docker-compose.prod.yml` is standalone (never combined with `-f docker-compose.yml`).
- The frontend Dockerfile's last stage stays the nginx static server, so CI and prod build it by default.
- LF line endings, UTF-8. Commits: `[Scope] Imperative subject`, branch `yehor/repo-setup`.

## Review Focus

- Vite HMR websocket through the edge nginx on `localhost:80`: an edit to a `.tsx` file updates the open page without a full reload and with no websocket error in the console.
- Plain HTTP through nginx still keeps upstream keepalive (`Connection ""` when there is no `Upgrade`), so prod behaviour does not change.
- Backend edit in `src/backend/core` (shared package, not only `api/`) reloads the API.
- Changing `uv.lock` / `bun.lock` rebuilds the image instead of syncing a lockfile into a stale venv / `node_modules`.
- Switching `make up` ↔ `make up-prod` replaces containers cleanly (same compose project and service names).

---

### Task 1: Dev and prod compose with hot reload

**Files:**
- Create: `docker-compose.prod.yml` (current `docker-compose.yml` verbatim, header comment says "production")
- Modify: `docker-compose.yml` (dev)
- Modify: `src/frontend/Dockerfile` (add `deps` and `dev` stages)
- Modify: `src/nginx/default.conf.template` (websocket upgrade)
- Modify: `Makefile` (Docker section)

- [ ] **Step 1: Frontend Dockerfile stages.** Order: `deps` (`oven/bun:1`, copy `package.json bun.lock`, `bun install --frozen-lockfile`), `dev` (from `deps`, `COPY . .`, `EXPOSE 80`, `CMD ["bun", "run", "dev", "--host", "0.0.0.0", "--port", "80", "--strictPort"]`, `HEALTHCHECK` using `bun -e` fetch of `http://127.0.0.1/` since the image has no wget), `build` (from `deps`, `COPY . .`, `bun run build`), final unnamed nginx stage unchanged. Vite on port 80 keeps the edge upstream `frontend:80` and the HMR port equal to the page port.

- [ ] **Step 2: nginx websocket.** Add at http level of the template:
  ```nginx
  map $http_upgrade $connection_upgrade {
      default upgrade;
      ''      '';
  }
  ```
  Replace `proxy_set_header Connection "";` with `proxy_set_header Upgrade $http_upgrade;` and `proxy_set_header Connection $connection_upgrade;`.

- [ ] **Step 3: Create `docker-compose.prod.yml`** as a copy of the current `docker-compose.yml`.

- [ ] **Step 4: Dev `docker-compose.yml`.** Same services as prod, plus:
  - `frontend`: `build.target: dev`; `develop.watch`: `sync` `./src/frontend` → `/app` (ignore `node_modules/`, `dist/`, `coverage/`); `rebuild` on `./src/frontend/package.json` and `./src/frontend/bun.lock`.
  - `api`: `command: ["uvicorn", "convertly_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload", "--proxy-headers", "--forwarded-allow-ips", "*"]`; `develop.watch`: `sync` `./src/backend` → `/app` (ignore `.venv/`, `storage/`, `**/__pycache__/`, `**/tests/`); `rebuild` on `./src/backend/uv.lock` and `./src/backend/**/pyproject.toml`.
  - `worker`: same watch as `api` but `sync+restart` instead of `sync`.
  - Header comment: dev stack, run with `make up`; prod is `docker-compose.prod.yml`.

- [ ] **Step 5: Makefile Docker section.**
  - `up`: `docker compose up --build --watch` (dev, help text "with hot reload").
  - `up-prod`: same `.env` bootstrap, `docker compose -f docker-compose.prod.yml up --build`.
  - `down` / `logs` unchanged (same project and service names cover both); note this in their help text.
  - Add `up-prod` to `.PHONY`.

- [ ] **Step 6: Validate configs.**
  Run: `docker compose config -q` and `docker compose -f docker-compose.prod.yml config -q`
  Expected: no output, exit 0.

- [ ] **Step 7: Verify dev reload.** `make up` in the background, wait for nginx healthy, then:
  - `curl -s http://localhost/api/health` returns 200.
  - Open `http://localhost/` in the browser pane; no console websocket errors.
  - Edit a visible string in a frontend component: page updates without reload (HMR). Revert.
  - Edit `src/backend/api/convertly_api/routers.py` (e.g. add a harmless comment): api logs show `Reloading`. Revert.
  - Edit `src/backend/worker/convertly_worker/main.py` comment: worker restarts. Revert.

- [ ] **Step 8: Verify prod.** `make down`, `make up-prod` in the background: `http://localhost/` serves the static build (`Cache-Control: no-cache` on `/`), `/api/health` returns 200. `make down`.

- [ ] **Step 9: Commit** `[Repo] Add Docker dev stack with hot reload` (body: why, Compose Watch over bind mounts on Windows).

### Task 2: Docs, CI and ownership

**Files:**
- Modify: `.github/workflows/ci.yml` (`docker` filter: add `docker-compose.prod.yml`)
- Modify: `.github/CODEOWNERS` (add `/docker-compose.prod.yml  @doting212 @LilConsul`)
- Modify: `.github/dependabot.yml` comment only if it names `docker-compose.yml` (the `docker-compose` ecosystem on `/` already scans both files)
- Modify: `AGENTS.md` (layout line, frontend/nginx description, commands table: `make up` dev with hot reload, `make up-prod`; Dependabot line)
- Modify: `src/frontend/AGENTS.md` (Docker dev runs Vite with HMR at `http://localhost/`)
- Modify: `README.md` (layout, Quick start, Docker section, Dependabot paragraph)

- [ ] **Step 1:** Make the edits above. Wording: dev = `docker-compose.yml`, hot reload via Compose Watch; prod = `docker-compose.prod.yml`, static frontend behind its own nginx.
- [ ] **Step 2:** Run `uv run --project src/backend pre-commit run --all-files`. Expected: all hooks pass (re-stage if a fixer changed files).
- [ ] **Step 3: Commit** `[Repo] Document the dev and prod compose files`.
