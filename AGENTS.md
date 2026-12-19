# convertly

A web app, HTTP API and CLI for converting files between formats: upload a file, pick a target format, download the result.

This file covers the whole repo. Before touching code, read the side you are working on:

- **Backend** (Python 3.14, uv workspace): [`src/backend/AGENTS.md`](src/backend/AGENTS.md)
- **Frontend** (React, shadcn, Bun): [`src/frontend/AGENTS.md`](src/frontend/AGENTS.md)

## Layout

```
src/backend/    uv workspace: core (conversion engine), cli, api (FastAPI), worker, scheduler
src/frontend/   React + Vite + shadcn + Tailwind
src/nginx/      edge reverse proxy (the only service published in Docker)
src/monitoring/ Prometheus config and alert rules, Grafana provisioning and dashboard (compose profile `monitoring`)
src/loadtest/   Locust scenarios that simulate visitors through the API (dev compose profile `loadtest`)
test-files/     small sample files of every category for trying conversions by hand; sources and licenses in its README
docs/           openapi.json: the API schema, and error-codes.md: what each error code means (the page
                `more_info` links to), both generated from the backend (do not edit); formats.md: every
                format, conversion and option, generated too
                info/: design and architecture (incl. redis-keys.md, completion-cache.md), howto/: guides
                (incl. development.md), cli/: the CLI guide, one page per command, GIFs in cli/img/,
                superpowers/: specs/ (designs) and plans/ (implementation plans)
.github/        CI workflow, Dependabot, CODEOWNERS, PR and issue templates, scripts/ (docs_headers.py, formats_docs.py, ...)
Makefile        entry point for setup, running and checks (`make help`)
docker-compose.yml (dev), docker-compose.prod.yml, .env.example, .pre-commit-config.yaml, .gitmessage
```

## How it fits together

```
browser ──► nginx ──/────► frontend (Vite in dev, static build in prod)
               └──/api/──► api (FastAPI) ──job──► Redis ──► worker ──► converters (core)
                              │                  ▲              │
                              │            scheduler (lock)     │
                              └────── shared storage volume ────┘
```

- **nginx** (`src/nginx/`): the edge reverse proxy and the only service published in Docker (`http://localhost/` in dev, `https://localhost/` in prod). `/api/` goes to the API unchanged. `/` is the frontend: in dev it is proxied to Vite, in prod nginx builds the frontend and serves the static files itself (the Dockerfile's `dev` and `prod` stages pick `frontend-dev.conf` or `frontend-static.conf`). Prod serves HTTPS with HTTP/2 on 443 (`https.conf.template`; certificate and key come from `TLS_CERT_FILE`/`TLS_KEY_FILE`, see `docs/howto/deploy-tls.md`) and port 80 only redirects, serves `/nginx-health` and the ACME challenge. Its upload limit follows `MAX_UPLOAD_SIZE`.
- **frontend**: in the dev stack (`docker-compose.yml`), the Vite dev server with HMR; in prod (`docker-compose.prod.yml`) there is no frontend container, the edge nginx serves the static build. Not published. Run outside Docker, Vite (`:5173`) proxies `/api` to the API.
- **api** (`:8000`, not published in Docker): every route lives under `/api/v1` (docs at `/api/docs`). Validates uploads, stores files, queues jobs, reports status, serves results. It never converts inline.
- **Redis**: the job queue between the API and the worker.
- **worker**: picks up jobs and runs the converter from `core`. The worker image is the only one with system tools (ffmpeg, LibreOffice, ...). It has two stages, `fast` and `slow`; the `worker` service serves `queue:fast` and `worker-slow` serves `queue:slow`. `WORKER_QUEUE` has no default and is not in `.env`: compose sets it per service and a worker refuses to start without it (a local run sets it on the command line). `worker-slow` takes its concurrency from `WORKER_SLOW_CONCURRENCY`. Inputs of `SLOW_QUEUE_MIN_SIZE` bytes or more, and converters with `queue = "slow"` (video, with ffmpeg), prefer `slow`, everything else `fast`; when only the other queue's live workers list the converter the job goes there. Otherwise it waits on a queue whose workers are unknown (none live, or an older worker that publishes no `converters`), so a deploy never fails a submit; only when both queues have live workers and none lists the converter does the API answer `501 missing_tool`.
- **Containers**: api, worker and scheduler images run as UID/GID 10001 (`convertly`) and own `/data`; a volume made by an older root stack needs `docker compose down -v` once. Two networks: `edge` (nginx, api, and the frontend in dev) and `internal` (`internal: true`: api, scheduler, workers, redis), so workers have no route out. The workers also have a read-only root filesystem, a tmpfs `/tmp` (also `HOME`), CPU, memory and `pids` limits (`WORKER_*` in `.env.example`); in dev, Compose Watch therefore rebuilds them instead of syncing.
- **scheduler**: the single process (one replica, guarded by the Redis lock `scheduler:lock`, so a second copy only waits) that dispatches pending jobs fairly to the broker, queues the unpack task of each new zip batch, requeues jobs of dead workers and cleans up expired files. The only service that puts tasks on the queues. Never converts.
- **monitoring** (compose profile `monitoring`, dev and prod; `docs/howto/monitoring.md`): Prometheus scrapes the API's `/metrics` (outside `/api/`, so nginx never routes it) on the internal network, plus a Redis exporter; Grafana shows the provisioned Convertly dashboard. Both bind to `127.0.0.1` only (prod publishes Grafana alone). The dev-only `loadtest` profile adds Locust (`src/loadtest/`, UI on `127.0.0.1:8089`), whose simulated visitors upload, convert, batch, cancel and download through the API (`docs/howto/load-testing.md`).
- **core**: pure conversion logic and the format registry, shared by the CLI, API and worker. The CLI converts locally without Redis.
- Configuration comes from environment variables and the root `.env` (template: [`.env.example`](.env.example)). Uploads and results expire after `FILE_TTL_SECONDS`.

## Commands

Use `make` from the repo root. On Windows, install it with `winget install ezwinports.make`.

| Command            | What it does                                                    |
| ------------------ | --------------------------------------------------------------- |
| `make install-dev` | deps for both sides, pre-commit hooks, commit template           |
| `make up`          | dev stack in Docker on http://localhost/, started detached and recreated, then hot reload (Compose Watch) until Ctrl+C |
| `make up-prod`     | production stack (`docker-compose.prod.yml`) on https://localhost/ (needs `TLS_CERT_FILE`/`TLS_KEY_FILE`) |
| `make down` / `logs` | stop / follow logs of either stack                            |
| `make sandbox-check` | builds the prod worker and checks its sandbox: UID 10001, read-only root, no egress, memory and time limits (CI runs the same script) |
| `make check`       | lint + typecheck + tests, both sides, plus `docs-check` (run before every PR) |
| `make docs-check`  | check the header of every docs page and that the formats docs are up to date |
| `make lint` / `format` / `typecheck` / `test` | add `-be` or `-fe` for one side      |
| `make install-cli` | global `convertly` command (editable)                           |
| `make bump VERSION=X.Y.Z` | set the version of the CLI and core everywhere it is written |
| `make release`     | publish the version on `master` to PyPI and GitHub Releases, after asking |
| `make api-types`   | regenerate `docs/openapi.json` and the frontend API types       |
| `make formats-docs` | regenerate `docs/formats.md` and the formats table in the CLI README |

## Working rules

- Keep changes on one side when possible. Anything crossing BE and FE (API shape, shared settings) is `[Shared]`.
- The stack runs in Docker. `docker-compose.yml` is the dev stack and `docker-compose.prod.yml` the production one; a service change usually belongs in both. Compose Watch syncs source into the dev containers (no bind mounts), and lockfile changes rebuild.
- New settings go into `convertly_core.settings` (services) or `convertly_core.core_settings` (engine, `CONVERTLY_*`) **and** `.env.example`.
- The API contract is `docs/openapi.json` (exported from FastAPI) and `src/frontend/src/lib/api/schema.d.ts` (generated from it). Both are committed and never edited by hand. `docs/error-codes.md` is generated by the same export (from the explanation each code carries in `convertly_core.errors`) and checked the same way. Pre-commit hooks regenerate them, `make api-types` does it by hand, and CI fails if they are stale. Dependabot does not run the hooks, so [`.github/workflows/dependabot-api-types.yml`](.github/workflows/dependabot-api-types.yml) regenerates both files on Dependabot PRs and pushes them to the branch (commit marked `[dependabot skip]`). CI starts on that commit only if the Dependabot secret `API_TYPES_PUSH_TOKEN` is set; without it, close and reopen the PR.
- `docs/formats.md` and the table between the `formats` markers in `src/backend/cli/README.md` come from the
  registered converters ([`.github/scripts/formats_docs.py`](.github/scripts/formats_docs.py)); never edit them by
  hand. A pre-commit hook regenerates them, `make formats-docs` does it by hand, and the CI job
  `[Shared] OpenAPI schema up to date` fails if they are stale.
- Pre-commit hooks must pass; never use `--no-verify`. Hooks that fix files (whitespace, LF line endings, ruff, Biome, docs headers) need a re-stage afterwards.
- All files use LF line endings and UTF-8. On Windows, do not let tools write CRLF.
- Every page in `docs/info/`, `docs/howto/`, `docs/cli/`, `docs/superpowers/specs/` and `docs/superpowers/plans/`
  starts with its `#` title, a blank line, then one header table: `| Status | Created | Updated | Owner |`.
  - Status (by hand): in `info/`, `howto/` and `cli/` it is `Draft`, `Planned` (not built yet), `Current`
    (matches the code) or `Outdated`; in `superpowers/` it is `Draft`, `Approved`, `Done` or `Superseded`.
    Change it in the same PR as the content.
  - Created and Updated (`YYYY-MM-DD`) come from git and are never typed by hand: the `[Repo] Docs headers`
    hook ([`.github/scripts/docs_headers.py`](.github/scripts/docs_headers.py)) fills Created once, from the
    commit that first added the page, and sets Updated to today whenever the page changed. For a new page,
    leave both cells empty.
  - Owner (by hand) links the GitHub profile of whoever to ask about the page and keeps it current.
  - `make docs-check` and the `[Shared] Docs headers` CI job validate every header.
- The root `README.md` stays short: what convertly is, how to start, and links into `docs/`. Details go into a
  docs page, not the README.

## Commits and PRs

- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org) as described in [`.gitmessage`](.gitmessage): `type(scope): imperative subject` (at most 72 chars, lowercase, no trailing period), e.g. `feat(be): add PDF to PNG converter`. Types: `feat`, `fix`, `docs`, `refactor`, `perf`, `test`, `build`, `ci`, `style`, `chore`, `revert`. Scope is optional: `be`, `fe` or `shared` (crosses both); omit it for repo-wide changes. Mark breaking changes with `!` or a `BREAKING CHANGE:` footer. Then a body explaining why, and `Refs #n` / `Closes #n`. No hook enforces the format.
- PRs use the same title format and fill in [`.github/pull_request_template.md`](.github/pull_request_template.md). Branch from `master`.
- [`.github/CODEOWNERS`](.github/CODEOWNERS) requests reviewers automatically: backend and repo files go to @yehorkarabanov and @LilConsul, frontend files to @valmtv and @Gilgamesh15, and the API contract (`docs/openapi.json`, `src/frontend/src/lib/api/`) to both. A new top-level folder needs an entry there.
- If you change a convention, update the matching `AGENTS.md` in the same PR.

## Releases

`convertly-cli` and `convertly-core` are published to PyPI and GitHub Releases by a `vX.Y.Z` tag on `master`,
which a maintainer creates with `make release`
([`.github/workflows/release.yml`](.github/workflows/release.yml), guide:
[`docs/howto/release.md`](docs/howto/release.md)). The other members are not published.

- Both share one version, changed only with `make bump`. A test checks that every place agrees.
- A Python library a converter needs goes into a `convertly-core` extra that `all` includes: the published
  CLI depends on `convertly-core[all]`, and `[BE] Package` in CI fails when something is missing.
- PyPI trusts the file name `release.yml` and the environments `pypi-core` and `pypi-cli`. Never rename them
  without changing the trusted publishers on PyPI.
- `core` and `cli` support Python 3.14 and newer (`>=3.14`: uv ignores an upper bound), the rest only 3.14.
  `[BE] Package` and the release install them on 3.14 and 3.15. When a new Python comes out, add it to both
  workflows and to the classifiers.
- `LICENSE` is copied into `src/backend/core` and `src/backend/cli`, because a package ships only files from
  its own folder. Keep the three identical.

## CI

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every PR: `[BE] Lint`, `[BE] Type check`, `[BE] Tests`, `[BE] Package` (installs the built CLI, converts a file and checks that `convertlyw` is there), `[FE] Lint`, `[FE] Type check`, `[FE] Tests`, `[FE] Build`, `[Shared] OpenAPI schema up to date`, `[Shared] Docs headers` and `[Docker] Build <image>`, each only when its side changed (a `changes` job decides; workflow edits run everything). A push to `master` runs only the tests. The same commands as `make check` run there, so a green `make check` locally should mean a green PR.

- Pin actions to a full commit SHA with the tag in a comment (`uses: owner/action@<sha> # vX.Y.Z`). Dependabot updates them weekly.
- [`.github/dependabot.yml`](.github/dependabot.yml) covers uv, Bun, the Dockerfiles, the compose files in the repo root and GitHub Actions. All updates, majors included, come as at most two PRs a week: every entry joins the `backend` or `frontend` multi-ecosystem group (`multi-ecosystem-group:` with `patterns: ["*"]`). `backend` takes uv, the Python Dockerfiles, the compose files and GitHub Actions; `frontend` takes Bun and the Dockerfiles that build the frontend (`src/frontend`, `src/nginx`). A new Dockerfile goes into the `directories` list of its side's `docker` entry; a new package directory needs its own entry in its side's group. Never add per-entry `groups` with `update-types`: a `[major]` group takes every dependency and splits the rest into one PR each. The groups set the commit prefixes `build(be)` and `build(fe)`; Dependabot adds the `: ` itself.
- Gate jobs with `if:` on the `changes` outputs, never with `on.<event>.paths`: a skipped workflow leaves required checks pending.
- Job names are the required status checks in the branch ruleset. Renaming one means updating the ruleset too.
