# convertly
A simple way of converting files.

## Layout

```
src/
  backend/          uv workspace (Python 3.14, ruff)
    core/           convertly-core: conversion engine + format registry
    cli/            convertly-cli: `convertly` command
    api/            convertly-api: FastAPI (upload, status, download)
    worker/         convertly-worker: background conversions (taskiq + Redis, coming)
  frontend/         Bun + Vite + React + shadcn + Biome
docker/             Dockerfiles for api, worker, frontend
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

## Docker

```sh
docker compose up --build   # app on http://localhost:8080
```
