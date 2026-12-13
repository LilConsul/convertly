# convertly
A simple way of converting files.

## Layout

```
src/
  backend/          uv workspace (Python 3.14, ruff)
    core/           convertly-core: conversion engine (formats, options, framework, models, converters)
    cli/            convertly-cli: `convertly` command (Click)
    api/            convertly-api: FastAPI (upload, status, download) + Dockerfile
    worker/         convertly-worker: background conversions (taskiq + Redis, coming) + Dockerfile
  frontend/         Bun + Vite + React + shadcn + Biome, Dockerfile
  nginx/            edge nginx: /api/ -> api; / -> Vite (dev) or the static frontend build (prod)
docker-compose.yml       dev stack: nginx + frontend + api + worker + redis, hot reload
docker-compose.prod.yml  production stack
docs/               openapi.json: the API schema the frontend types are generated from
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

### Global CLI

`make install-cli` installs `convertly` as a global command (`uv tool`), so it works outside the repo. The install is editable and points at this checkout:

- Code changes are live. After `git pull`, or on another branch, `convertly` runs whatever is checked out now.
- Rerun `make install-cli` when dependencies or the `[project.scripts]` entry points in `src/backend/{cli,core}/pyproject.toml` change. Editable installs do not pick those up.
- Moving or deleting the clone breaks the command. `make uninstall-cli` removes it, with its tab completion.

## Backend

```sh
cd src/backend
uv sync --all-extras        # everything, for local dev
uv sync --extra cli         # or just one target: cli | api | worker
uv run convertly --help     # CLI
uv run convertly            # no arguments: the wizard, in a terminal
uv run convertly photo.png -t jpg                # short form: FILE and -t, no `convert`
uv run convertly photo.png -t jpg --dry-run      # show what would be written
uv run convertly photo.png -t jpg --json         # the result as JSON on stdout
uv run convertly convert photo.png --to jpg --quality 80
uv run convertly a.png "shots/*.png" photos/ -r -t webp   # a batch: files, globs and folders (-r)
uv run convertly photos/ -r -t webp -o out/ -j 4          # four files at a time, results under out/
uv run convertly photos/ -r -t webp --skip-existing       # rerun: convert only what is missing
uv run convertly "photos/*.jpg" -t jpg --quality 70 --replace  # in place; originals to the trash
uv run convertly formats                 # what converts to what
uv run convertly formats video           # look up a category, format, file, .ext or MIME type
uv run convertly formats image           # a converter's options
uv run convertly formats --to gif --json # flags and JSON for scripts
uv run convertly completion install       # tab completion for your shell (bash, zsh, fish, powershell)
uv run convertly completion show bash     # or print the script and load it yourself
uv run convertly completion uninstall     # remove the scripts, their start-up lines and Tab's cache
```

A batch is taken when you give several files, a glob, a folder or `-r`; one plain file works as before.
A folder needs `-r`, and hidden files are left out. Quote globs (`"*.png"`) so every shell passes them
on. Files convert in parallel (`-j/--jobs`, default one per CPU). Output names are `<stem>.<target>`
next to the input, or in `-o DIR` keeping the folder structure; `--name "{stem}-small.{ext}"` sets the
name (`{stem}`, `{ext}`, `{source_ext}`, `{n}`; a template with no dot gets `.{ext}` added, so
`--name "{n}_{stem}"` writes `1_photo.webp`), and two files that would clash are numbered (`a-1.webp`).
An output never replaces an input, whatever the flags: one that would land on an input is numbered too.
The exception is `--replace`, which converts in place: once a file's result is written, its original
goes to the system trash (never deleted), and a file already in the target format is re-encoded under
its own name. It works for one file too, cannot be combined with `-o` or `--name`, and if the trash
fails both files stay and that file counts as failed. That includes a drive Windows has no Recycle Bin
for (a USB stick, a network share) or a file too big for it: convertly checks that the trash kept the
file, and puts it back if Windows deleted it instead.
A file whose output exists fails, unless you pass `--overwrite`, `--skip-existing` or `--update` (only
when the input is newer); the three exclude each other. `--fail-fast` stops starting files after the
first failure, `--dry-run` prints the plan (and exits `4` or `2` when planning alone already fails or
finds nothing to do), and `--json` prints one object with every file.
An option only some converters have is used where it fits and dropped elsewhere; the summary says where.

Exit codes: `0` converted (or nothing left to do), `1` unexpected error, `2` usage (unknown or unsupported
format, invalid option, a folder without `-r`, an empty batch, or every file skipped as unsupported),
`3` input problem, `4` some files in a batch failed, `5` a required tool is missing, `6` the conversion
failed or timed out, `130` interrupted (Ctrl+C: the summary still prints what finished).

Tab answers from a small catalog cached per Python environment, which refreshes itself after a
`convert` or `formats` run: if a new converter or option does not show up on Tab, run
`convertly formats` once. In bash and PowerShell, a word that is clearly a path (`./ph`, `sub\`)
completes in the shell without starting convertly; after updating convertly, run
`convertly completion install` again to get the newest script. The cache lives in
`%LOCALAPPDATA%\convertly` on Windows, `~/Library/Caches/convertly` on macOS and
`~/.cache/convertly` elsewhere (`CONVERTLY_CACHE_DIR` overrides it; its format is in
[`docs/info/completion-cache.md`](docs/info/completion-cache.md)). Under WSL, install `convertly` from the Linux disk (a clone in `~`, not
`/mnt/c` or `/mnt/d`), or every run reads its code through the slow Windows file bridge.

```sh
uv run convertly-api        # API on http://localhost:8000 (docs at /api/docs)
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

Hooks that fix files (whitespace, CRLF → LF, ruff, Biome) fail the commit after fixing. Review the changes, `git add` them and commit again.

## Commit messages

```
feat(be): add PDF to PNG converter     ← type(scope): imperative subject, max 72 chars

Explain why the change is needed.      ← optional body, wrapped at 72

Refs #123                              ← optional: Refs / Closes #issue
```

Messages follow [Conventional Commits](https://www.conventionalcommits.org). Types: `feat`, `fix`, `docs`, `refactor`, `perf`, `test`, `build`, `ci`, `style`, `chore`, `revert`. The scope is optional: `be` backend, `fe` frontend, `shared` crosses both; leave it out for repo-wide tooling, docs and config. Mark a breaking change with `!` before the colon (`feat(be)!: ...`) or a `BREAKING CHANGE:` footer. `make install-dev` sets [`.gitmessage`](.gitmessage) as the commit template, so `git commit` opens the editor with this guidance. The format is not enforced by a hook.

## CI

GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) checks every pull request with separate checks per step: `[BE] Lint`, `[BE] Type check`, `[BE] Tests`, `[FE] Lint`, `[FE] Type check`, `[FE] Tests`, `[FE] Build`, `[Shared] OpenAPI schema up to date`, and `[Docker] Build <image>` for `api`, `worker`, `frontend` and `nginx`. Backend jobs run only when `src/backend/` changes and frontend jobs only when `src/frontend/` changes. Editing a workflow runs everything. A push to `master` runs only the tests. A newer push to the same PR cancels the older run.

Dependencies, the Bun cache and Docker layers are cached between runs. Actions are pinned to commit SHAs.

### Dependabot

[`.github/dependabot.yml`](.github/dependabot.yml) checks every ecosystem weekly: uv (`src/backend`), Bun (`src/frontend`), the Dockerfiles (`api`, `worker`, `frontend`, `nginx`), the compose files in the repo root and the GitHub Actions. Minor and patch updates come as one grouped PR per entry; each major update gets its own PR. PR titles follow Conventional Commits (`build(be): ...`, `build(fe): ...`, `build: ...`, `ci: ...`), and CI runs on them like on any other PR.

## Docker

```sh
make up                     # dev:  start detached (rebuilt, recreated), then watch for changes
make up-prod                # prod: docker compose -f docker-compose.prod.yml up --build
make logs                   # follow logs
make down                   # stop
```

`make up` and `make up-prod` first check that Docker is installed and the daemon is running, and create `.env` from `.env.example` if it is missing.

Only the `nginx` service is published, on port 80:

- `http://localhost/` serves the frontend: proxied to the Vite dev server in the dev stack; in prod the edge nginx builds the frontend and serves the static files itself (no frontend container).
- `http://localhost/api/` goes to the API, e.g. `http://localhost/api/v1/health` and the docs at `http://localhost/api/docs`.

`make up` starts the dev stack in the background (`up --detach --build --force-recreate`) and then runs `docker compose watch` in the terminal, which prints only sync events. Ctrl+C stops hot reload but leaves the stack running; use `make logs` for logs and `make down` to stop. While the watcher runs, Compose Watch copies your edits into the containers: the page hot-reloads, the API restarts on Python changes (including `core`), and the worker restarts. Changing `uv.lock`, `package.json` or `bun.lock` rebuilds the image. There are no bind mounts, so this works on Windows too.

The API, frontend (dev), worker and Redis are reachable only inside the compose network. nginx takes its upload limit from `MAX_UPLOAD_SIZE` in `.env`, so it never rejects a file the API accepts.
