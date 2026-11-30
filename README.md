# convertly
A simple way of converting files.

## Layout

```
src/
  backend/          uv workspace (Python 3.14, ruff)
    core/           convertly-core: conversion engine + format registry
    cli/            convertly-cli: `convertly` command
    api/            convertly-api: FastAPI (upload, status, download) + Dockerfile
    worker/         convertly-worker: background conversions (taskiq + Redis, coming) + Dockerfile
  frontend/         Bun + Vite + React + shadcn + Biome, Dockerfile
docker-compose.yml  frontend + api + worker + redis
docs/               design notes
```

## Backend

```sh
cd src/backend
uv sync --all-extras        # everything, for local dev
uv sync --extra cli         # or just one target: cli | api | worker
uv run convertly --help     # CLI
uv run convertly-api        # API on http://localhost:8000
uv run pytest
uv run ruff check . && uv run ruff format .
```

## Frontend

```sh
cd src/frontend
bun install
bun dev                     # http://localhost:5173, proxies /api to :8000
bun run lint                # biome
bun run build
```

## Pre-commit hooks

Hooks live in `.pre-commit-config.yaml` and run on every `git commit`. They need the backend and frontend dependencies installed (`uv sync` and `bun install` above), because they call the locked ruff, ty, Biome and tsc.

```sh
uv run --project src/backend pre-commit install            # once per clone
uv run --project src/backend pre-commit run --all-files    # run every hook on demand
```

| Hook                                                     | Runs on                              |
| -------------------------------------------------------- | ------------------------------------ |
| `[Repo]` whitespace, end of file, LF line endings, merge markers, large files, case conflicts, YAML/TOML/JSON syntax | all files |
| `[BE] Lint (ruff)`, `[BE] Format (ruff)`, `[BE] Type check (ty)` | `src/backend/` only           |
| `[FE] Lint & format (biome)`, `[FE] Type check (tsc)`    | `src/frontend/` only                 |

Hooks that fix files (whitespace, CRLF → LF, ruff, Biome) fail the commit after fixing. Review the changes, `git add` them and commit again.

## Docker

```sh
docker compose up --build   # app on http://localhost:8080
```
