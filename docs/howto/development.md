# Development

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-11-30 | 2026-12-19 | [Denys Shevchenko](https://github.com/LilConsul) |

How to set up a clone, run the stack and get a change through the checks. The rules every change
follows (layout, settings, API contract, commits) are in [`AGENTS.md`](../../AGENTS.md); the
backend and frontend each have their own `AGENTS.md` too.

## Layout

```
src/
  backend/          uv workspace (Python 3.14, ruff)
    core/           convertly-core: conversion engine (formats, options, framework, models, converters)
    cli/            convertly-cli: `convertly` command (Click)
    api/            convertly-api: FastAPI (upload, status, download) + Dockerfile
    worker/         convertly-worker: background conversions (taskiq + Redis) + Dockerfile
    scheduler/      convertly-scheduler: dispatches jobs, requeues lost ones, cleans up
  frontend/         Bun + Vite + React + shadcn + Biome, Dockerfile
  nginx/            edge nginx: /api/ -> api; / -> Vite (dev) or the static frontend build (prod)
docker-compose.yml       dev stack: nginx + frontend + api + workers + scheduler + redis, hot reload
docker-compose.prod.yml  production stack
docs/               openapi.json: the API schema the frontend types are generated from
  cli/              the CLI guide, one page per command
  info/             design and architecture
  howto/            guides like this one
Makefile            entry point for common tasks (`make help`)
.github/            CI workflow, Dependabot, CODEOWNERS, PR and issue templates
```

## Quick start

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), [Bun](https://bun.sh) and, to run the full stack, [Docker](https://docs.docker.com/get-docker/).

```sh
make install-dev    # backend + frontend deps, pre-commit hooks, commit template
make up             # dev stack in Docker with hot reload: http://localhost/
make check          # lint + typecheck + test, backend and frontend
make help           # all targets
```

`lint`, `format`, `typecheck` and `test` each have `-be` / `-fe` variants, e.g. `make test-fe`.

### Windows

Install make with `winget install ezwinports.make`, then open a new terminal. The recipes need no particular shell, so `make` works from PowerShell, cmd or Git Bash.

## Backend

```sh
cd src/backend
uv sync --all-extras        # everything, for local dev
uv sync --extra cli         # or just one target: cli | api | worker
uv run convertly --help     # the CLI: see docs/cli
uv run convertly-api        # API on http://localhost:8000 (docs at /api/docs)
uv run pytest
uv run ruff check . && uv run ruff format .
```

The CLI has its own guide: [`docs/cli`](../cli/README.md).

### Lua functions

The Redis Functions library is formatted with StyLua and linted with Selene as one joined
program, so shared helpers resolve in the same scope as Redis loads them. Both tools are a dev
dependency of the backend: `uv sync` installs the pinned binaries for your platform (Windows,
Linux or macOS) from `src/backend/tools/lua`, and `uv run stylua` / `uv run selene` runs them.
Neither is on PyPI, so that package downloads their GitHub releases, checks each SHA-256 and runs
`--version` once, so a binary for the wrong CPU fails the install. To update one, change its URL,
file names and hashes in `src/backend/tools/lua/pyproject.toml` and bump its `version`. Intel Macs
stay on Selene 0.26.1, the last release with an Intel macOS build; CI lints with the newer one.
`make lint-be` checks formatting and lint; `make format-be` applies StyLua formatting. The pre-commit
hooks also format and lint Lua files.

### The ffmpeg of `convertly install`

`convertly install ffmpeg` downloads a pinned build: the wheel of
[`imageio-ffmpeg`](https://pypi.org/project/imageio-ffmpeg/) for the system, which is only unpacked, never
imported. Its links, sizes and SHA-256 are in `cli/convertly_cli/install/builds.py`. To move to a newer
release, rewrite that file from PyPI, then install the new build and convert something with it:

```sh
uv run --no-project --python 3.14 python .github/scripts/ffmpeg_builds.py 0.8.2
```

The tests of the video converters need an ffmpeg, from PATH or from `uv run convertly install ffmpeg`;
without one they skip. CI installs it.

## Frontend

```sh
cd src/frontend
bun install
bun dev                     # http://localhost:5173, proxies /api to :8000
bun run lint                # biome
bun run build
```

## API types

The frontend is typed against the backend's OpenAPI schema:

1. `docs/openapi.json` is exported from the FastAPI app (no server needed).
2. `src/frontend/src/lib/api/schema.d.ts` is generated from it with `openapi-typescript`.
3. The frontend calls the API through a typed `openapi-fetch` client, so `[FE] Type check` fails when an API change breaks it.

Both files are committed. The pre-commit hooks regenerate them when the backend API changes, and the commit stops so you can stage them. To do it by hand:

```sh
make api-types
```

CI regenerates both on every PR and fails if the committed files differ.

## Pre-commit hooks

Hooks live in `.pre-commit-config.yaml` and run on every `git commit`. They need the backend and frontend dependencies installed (`uv sync` and `bun install` above), because they call the locked ruff, ty, Biome and tsc. `make install-dev` installs both the dependencies and the hooks.

```sh
uv run --project src/backend pre-commit install            # once per clone (done by make install-dev)
uv run --project src/backend pre-commit run --all-files    # run every hook on demand
```

| Hook                                                     | Runs on                              |
| -------------------------------------------------------- | ------------------------------------ |
| `[Repo]` whitespace, end of file, LF line endings, merge markers, large files, case conflicts, YAML/TOML/JSON syntax | all files |
| `[BE] Lint (ruff)`, `[BE] Format (ruff)`, `[BE] Type check (ty)` | `src/backend/` only           |
| `[FE] Lint & format (biome)`, `[FE] Type check (tsc)`    | `src/frontend/` only                 |
| `[BE] Generate OpenAPI schema`, `[FE] Generate API types` | `src/backend/{api,core}/`, the schema, the types |
| `[Shared] Generate formats docs`                         | `src/backend/{core,cli}/`, `docs/formats.md` |

Hooks that fix files (whitespace, CRLF → LF, ruff, Biome) fail the commit after fixing. Review the changes, `git add` them and commit again.

## Commit messages

```
feat(be): add PDF to PNG converter     ← type(scope): imperative subject, max 72 chars

Explain why the change is needed.      ← optional body, wrapped at 72

Refs #123                              ← optional: Refs / Closes #issue
```

Messages follow [Conventional Commits](https://www.conventionalcommits.org). Types: `feat`, `fix`, `docs`, `refactor`, `perf`, `test`, `build`, `ci`, `style`, `chore`, `revert`. The scope is optional: `be` backend, `fe` frontend, `shared` crosses both; leave it out for repo-wide tooling, docs and config. Mark a breaking change with `!` before the colon (`feat(be)!: ...`) or a `BREAKING CHANGE:` footer. `make install-dev` sets [`.gitmessage`](../../.gitmessage) as the commit template, so `git commit` opens the editor with this guidance. The format is not enforced by a hook.

## CI

GitHub Actions ([`.github/workflows/ci.yml`](../../.github/workflows/ci.yml)) checks every pull request with separate checks per step: `[BE] Lint`, `[BE] Type check`, `[BE] Tests`, `[BE] Package`, `[FE] Lint`, `[FE] Type check`, `[FE] Tests`, `[FE] Build`, `[Shared] OpenAPI schema up to date`, and `[Docker] Build <image>` for `api`, `worker`, `frontend` and `nginx`. Backend jobs run only when `src/backend/` or `.github/scripts/` changes and frontend jobs only when `src/frontend/` changes. Editing a workflow runs everything. A push to `master` runs only the tests. A newer push to the same PR cancels the older run.

Dependencies, the Bun cache and Docker layers are cached between runs. Actions are pinned to commit SHAs.

### Releases

A version tag publishes the CLI to PyPI and GitHub Releases: see [Release the CLI](release.md).

### Dependabot

[`.github/dependabot.yml`](../../.github/dependabot.yml) checks every ecosystem weekly: uv (`src/backend`), Bun (`src/frontend`), the Dockerfiles, the compose files in the repo root and the GitHub Actions. All updates, majors included, come as at most two PRs a week: `backend` (uv, the Python Dockerfiles, the compose files, Actions; titles `build(be): ...`) and `frontend` (Bun and the Dockerfiles that build the frontend; `build(fe): ...`). A workflow regenerates the API types on Dependabot PRs, and CI runs on them like on any other PR.

## Docker

```sh
make up                     # dev:  start detached (rebuilt, recreated), then watch for changes
make up-prod                # prod: docker compose -f docker-compose.prod.yml up --build
make logs                   # follow logs
make down                   # stop
```

`make up` and `make up-prod` first check that Docker is installed and the daemon is running, and create `.env` from `.env.example` if it is missing.

### Configuration (`.env`)

Both compose files read their settings from `.env` in the repo root, and Compose refuses to start without it. The file is git-ignored; [`.env.example`](../../.env.example) is the committed template with every setting and its default. `make up`, `make up-prod` and `make sandbox-check` copy the template to `.env` on first run and never overwrite an existing one, so after pulling a change that adds a setting, compare your `.env` with `.env.example` (or delete `.env` to start over). Without `make`, create it by hand:

```sh
cp .env.example .env
```

Edit `.env` to change a setting for your machine; a new setting goes into `.env.example` as well (see `AGENTS.md`).

Only the `nginx` service is published, on port 80:

- `http://localhost/` serves the frontend: proxied to the Vite dev server in the dev stack; in prod the edge nginx builds the frontend and serves the static files itself (no frontend container).
- `http://localhost/api/` goes to the API, e.g. `http://localhost/api/v1/health` and the docs at `http://localhost/api/docs`.

`make up` starts the dev stack in the background (`up --detach --build --force-recreate`) and then runs `docker compose watch` in the terminal, which prints only sync events. Ctrl+C stops hot reload but leaves the stack running; use `make logs` for logs and `make down` to stop. While the watcher runs, Compose Watch copies your edits into the containers: the page hot-reloads, the API restarts on Python changes (including `core`), and the worker restarts. Changing `uv.lock`, `package.json` or `bun.lock` rebuilds the image. There are no bind mounts, so this works on Windows too.

The API, frontend (dev), worker and Redis are reachable only inside the compose network. nginx takes its upload limit from `MAX_UPLOAD_SIZE` in `.env`, so it never rejects a file the API accepts.
