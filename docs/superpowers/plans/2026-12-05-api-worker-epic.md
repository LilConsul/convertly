# API and Worker Epic: Phased Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-07 | 2026-12-07 | [Denys Shevchenko](https://github.com/LilConsul) |

> **For agentic workers:** REQUIRED SUB-SKILL: every subagent that writes code loads
> `superpowers:test-driven-development` itself, as its first action, and follows it (failing
> test first, watch it fail, minimal code, refactor). Use superpowers:subagent-driven-development
> or superpowers:executing-plans to run a phase. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the HTTP API (`src/backend/api`) and the background worker
(`src/backend/worker`) around `convertly_core`, as specified in epic
[#44](https://github.com/LilConsul/convertly/issues/44) and its sub-issues #45–#53.

**Done when** (from the epic):
- Every sub-issue is closed.
- The frontend can upload, convert with a live progress bar and download, using only
  documented endpoints.
- `docker compose up` runs the API, several workers, the scheduler and Redis, and survives a
  worker being killed mid-job.
- Files are private to their session and deleted after expiry.

**References:**
- Redis keys: [`docs/info/redis-keys.md`](../../info/redis-keys.md). Use those names; a
  changed key updates that file in the same PR.
- Core: [`docs/info/core-architecture.md`](../../info/core-architecture.md).
- Conventions: [`src/backend/AGENTS.md`](../../../src/backend/AGENTS.md).

Branch: `feat/api-worker-foundation`. Phases 0 and 1 are commit `69ab9ad`.

## Global constraints

Put these in every subagent brief:

- Use `uv` (`uv run pytest`, `uv add --package ...`), never bare `python` or `pip`.
- **Settings are not a dependency.** Import the cached singleton
  (`from convertly_core.settings import settings`). Never write `SettingsDep` or
  `Depends(get_settings)`. Tests swap the singleton with the `use_settings` fixture from
  `integration_tests/conftest.py`.
- **API layout: one folder per domain, three layers.** Each domain (`system/`, `sessions/`,
  `files/`, `conversions/`, and later `batches/`, `events/`, `queue/`) holds:
  - `router.py`: HTTP only.
  - `service.py`: the domain logic.
  - `repository.py`: Redis only.
  - `schemas.py`: the domain's `...In` / `...Out` models.

  Cross-cutting HTTP plumbing lives in `common/`.
- **Core layout:** `engine/`, `framework/`, `formats/` and `converters/` hold the conversion
  logic. `infra/` holds what the services share: keys, records, storage and logs. Core never
  imports web or queue libraries.
- CI has no Redis. Tests use `fakeredis[lua]` and taskiq's `InMemoryBroker`. Tests that span
  members go in `src/backend/integration_tests/`.
- After `api/` or `core/` changes, run `make api-types`. `make check` must pass before a
  phase is done.
- Subagents do not commit, push or switch branches; the main session reviews and commits.

## Phase 0: groundwork (done)

- [x] Core `Job` model (`engine/jobs.py`, `schema_version: Literal[1]`) and
  `run_job(job, *, secrets=None, progress=None)`. Secrets are never stored on the `Job`.
- [x] Progress hook: `Progress(fraction, stage)`, `convert(..., progress=)`, and
  `Converter.report_progress()`. The image converter reports `decode` and `encode`.
- [x] `run_tool()` (`framework/process.py`): an argument list, a timeout, kills the whole
  process tree on timeout, error code `timeout`. Setting: `CONVERTLY_TOOL_TIMEOUT_SECONDS`.
- [x] One service `Settings` that composes `CoreSettings` as `settings.core`.
  `FILE_TTL_SECONDS` is 24 h; the upload limit and `max_input_size` are both 200 MB.
- [x] Dependencies: taskiq, taskiq-redis and redis on api and worker; prometheus-client on
  api.
- [x] Redis in both compose files: AOF with `everysec`, `noeviction`, a `redis-data`
  volume, a healthcheck, and `depends_on: service_healthy`.

## Phase 1: thin end-to-end slice (done)

Session → upload → conversion queued → worker converts → status polled → result downloaded.

- [x] #45 foundation:
  - every route under `/api/v1`;
  - one error body (`trace`, `status_code`, `errors[]`), 400 instead of 422, an `ErrorCode`
    enum, and core error codes mapped to HTTP statuses;
  - `X-Request-ID`;
  - `health`, `ready`, `limits` and `formats`;
  - Redis down → 503 + `Retry-After`.
- [x] #52 sessions (minimal):
  - a signed `HttpOnly` cookie and `POST /sessions` bearer tokens;
  - only the token's hash is stored, with a sliding TTL;
  - `401 session_expired`, and another session's resource is 404.
- [x] #46 files (minimal):
  - streaming multipart upload into content-addressed blobs, with the format detected from
    the content;
  - 413 / 415;
  - same content in the same session → 200 with the existing file;
  - downloads are attachments with `nosniff`;
  - `DELETE` answers 409 while the file is pinned.
- [x] #47 conversions (minimal):
  - validation before queuing;
  - the source pin and the record are created in one Lua script;
  - 202 + `Location` + `Retry-After`;
  - status and list endpoints.
- [x] #48 worker (minimal):
  - taskiq `RedisStreamBroker` on `queue:fast`, consumer group `workers` starting at `0`;
  - compare-and-set status;
  - the final status and the pin removal are set atomically;
  - `worker:{id}` heartbeat.
- [x] The frontend calls the `/api/v1` paths. `openapi.json` and `schema.d.ts` are regenerated.
- [x] **Smoke test against real Redis** (done 2026-12-07, see Phase 2 acceptance): run `docker compose up -d --build`;
  then, with curl, get a session, upload a PNG, convert it to **jpg**, poll the status and
  download the result; then `docker compose down`. png→webp is not registered until #23.

## Phase 2: reliability

Detailed plan: [`2026-12-06-phase-2-reliability.md`](2026-12-06-phase-2-reliability.md). Local
dev without Redis needs a decision first (the API would have to run the worker's task, which
the import rules forbid); secrets move to #26.

Tasks:
- [x] **Shared Lua scripts in `convertly_core.infra`** (plain strings, no Redis import), so the
  API, worker and scheduler cannot drift apart. Do this first; the scheduler tasks below use it.
  - *take a file reference*: create `file:{id}` + `files:owner` + `files:expiry`, `refs + 1`,
    remove the blob from `blobs:orphan`. Today it is copied in `files/repository.py`
    (`_CREATE_UPLOAD`) and `worker/tasks.py` (`_SUCCEED`).
  - *release a file reference*: refuse while pinned, delete `file:{id}` and its index entries
    (`files:owner`, `files:expiry`, `files:hash`), `refs - 1`, at 0 add to `blobs:orphan`.
    Today only in `files/repository.py` (`_DELETE_FILE`); the expiry sweep reuses it.
  - *status transitions* of `conv:{id}` (start, succeed, fail, and later cancel and requeue),
    with the pin removal. Today in `worker/tasks.py`; cancel (API) and stale-pin cleanup
    (scheduler) need the same compare-and-set.
- [x] Fixes from the Phase 1 review (done):
  - a disk or Redis error while storing the result marks the conversion `failed` and unpins
    it (a Redis that is down for the failure write too still leaves it `in_progress`: the
    scheduler's stale-pin cleanup below has to cover that);
  - `queue:fast` is trimmed to `QUEUE_MAXLEN`;
  - Redis calls time out after `REDIS_TIMEOUT_SECONDS` (API and worker);
  - a progress callback that raises is logged and never fails a conversion;
  - the session cookie is sent again on every use, so its `Max-Age` slides;
  - a non-ASCII credential is `401`, not `500`.
- [x] Also from the Phase 1 review (secrets moved to #26):
  - give `conv:{id}` and `convs:owner:{owner}` a lifetime: the expiry sweep deletes them with
    their files;
  - the conversion left `not_started` when queuing fails (see Known gaps): mark it `failed`
    and unpin in the same request, or let the scheduler requeue it;
  - secrets: `secret:{conv_id}` (`GETDEL`), never stored in `options` or returned.
- [x] #48 worker:
  - leases and heartbeats;
  - limited retries for crashes (never for a `ConvertlyError`);
  - a cancelled job is acknowledged and not re-queued;
  - a message with an unknown `schema_version` goes back for another worker;
  - graceful shutdown on SIGTERM;
  - `current_jobs` in `worker:{id}`.
- [x] #48 scheduler process `convertly-scheduler`:
  - its own compose service, one replica, guarded by `scheduler:lock`;
  - its own Dockerfile, which needs Dependabot and CODEOWNERS entries.
- [x] #47 fair dispatcher in the scheduler:
  - `pending:{queue}:{owner}` and `pending:{queue}:sessions`;
  - jobs move into the broker round-robin, only as many as there are free worker slots;
  - it writes queue positions.
- [x] #47 `DELETE /v1/conversions/{id}`: sets the cancel flag. The worker kills the process
  tree, removes the work dir and reports `cancelled`.
- [x] #47 `Idempotency-Key` (`idem:{owner}:{key}`): 409 `idempotency_key_reused` or
  `request_in_progress`.
- [x] #47 result reuse within a session (`reuse:{owner}:{hash}`).
- [x] #47 the slow queue (`queue:slow`), chosen by converter and input size; separate fast
  and slow worker images.
- [x] #46 cleanup jobs in the scheduler:
  - sweep `files:expiry` every minute, deleting only unpinned files through the shared
    *release a file reference* script;
  - clear stale pins;
  - `blobs:orphan` with a 5-minute grace period;
  - hourly reconciliation of `blobs/` against Redis;
  - remove work dirs left by dead workers.
- [ ] #48 local dev without Redis (in-memory broker, with a warning at start).

Acceptance (run against `docker compose up` on 2026-12-07; all passed):
- [x] `docker compose restart redis` loses no queued job: 20 jobs queued with the workers
  stopped (4 already in the stream), Redis restarted, workers started: 20 `succeeded`, each on
  attempt 1.
- [x] A worker killed mid-job: `docker compose kill worker-slow` during a 100 MB PNG→jpg, worker
  started again; the scheduler logged "lost its worker; requeueing" about 80 s later and the job
  `succeeded` on attempt 2.
- [x] `docker compose stop worker-slow` during a job: the stop waited for it (`succeeded`,
  attempt 1, stop took about 2 s).
- [x] A second scheduler dispatches nothing twice: with `--scale scheduler=2` only the lock
  holder dispatched (34 vs 0); 10 jobs `succeeded` on attempt 1. Killing the holder: the second
  took the lock 14 s later (lock TTL 15 s) and dispatched the next jobs.
- [x] Phase 1 smoke test: session, PNG upload, jpg conversion, download (`ff d8 ff`,
  `Content-Disposition: attachment`, `nosniff`).

## Phase 3: user-facing features

- [ ] #50 progress over SSE:
  - the worker appends to `conv:{id}:events` and `session:{owner}:events`, throttled to at
    most every 250 ms or 1 %;
  - one shared `XREAD BLOCK` reader per API process, handing events to clients through
    asyncio queues;
  - endpoints `GET /v1/events`, `/v1/conversions/{id}/events` and `/v1/batches/{id}/events`;
  - `Last-Event-ID` resume, a snapshot event on connect, `: ping` every 15 s;
  - nginx: `proxy_buffering off` and a long `proxy_read_timeout` on these routes.
- [ ] #50 progress from the converters: the WebP search, PDF pages, and ffmpeg `-progress`.
- [ ] #51 batches:
  - `POST /v1/batches` from file ids or a zip upload, with zip-slip and zip-bomb guards;
  - status and combined progress;
  - a streamed archive;
  - `DELETE`;
  - `POST /v1/conversions` with several targets creates a batch.
- [ ] #47 `GET /v1/conversions/{id}/preview` (the worker renders the thumbnails);
  `GET /v1/queue`.
- [ ] **Frontend flow** (no sub-issue yet; FE owners):
  - call `GET /v1/session` first;
  - drag-and-drop upload, skipping it if `GET /v1/files?sha256=` finds the file;
  - convert, then show progress over one `EventSource`;
  - download.

## Phase 4: hardening

- [ ] #49 sandboxing:
  - workers run non-root with a read-only root filesystem, with no network egress;
  - CPU and memory caps per container, plus `RLIMIT_AS` and CPU time per tool;
  - a fresh profile and home dir for each tool call;
  - optional ClamAV.
- [ ] #52 the rest:
  - a required CSRF header (e.g. `X-Requested-With`) on state-changing requests;
  - rate limits per session and per IP, with `X-RateLimit-*` headers, 429, and failing
    closed (503) when Redis is down;
  - quotas: concurrent conversions, storage, batch size;
  - share links;
  - a privacy statement.
- [ ] #46 the rest:
  - downloads: `Range` / 206, `ETag` / 304, `?delete_after_download`;
  - uploads: the `Content-Digest` check, `GET /v1/files?sha256=`, the free-space check, and
    `keep_days`.
- [ ] #45 the rest:
  - structured JSON logs;
  - generated error-code pages for `more_info`;
  - the `Deprecation` / `Sunset` policy;
  - `GET /v1/converters` and `/v1/converters/{name}`.
- [ ] #48 metrics: workers write counters to `metrics:*`; the API serves `/metrics` outside
  `/api/`.

## Throughout: #53 testing

- [ ] Contract fuzzing with schemathesis in CI. A hook creates a session and adds the CSRF
  header. It can start as soon as the error model is stable (it already is).
- [ ] End-to-end tests with real Redis (testcontainers or compose): upload → convert → SSE →
  download; batches; cancellation; session isolation.
- [ ] Scripted chaos tests: kill a worker mid-job, stop Redis, fill the disk.
- [ ] Load tests (k6 or locust), with the results in the README.
- [ ] A Python client generated from the OpenAPI spec for the CLI's `--remote` (#43); CI
  fails when it is stale.

## Open decisions and housekeeping

- [ ] **Missing sub-issue for the frontend flow** (Phase 3). Assign it to @valmtv and
  @Gilgamesh15.
- [ ] **TLS in production:** #52 cookies are `Secure`, and `docker-compose.prod.yml` has no
  TLS. Decide whether nginx terminates TLS or a proxy in front of it does.
- [ ] **Error codes `password_required` / `wrong_password`** come with #26 (PDF base).
  `digest_mismatch` comes with the rest of #46.
- [ ] **Outdated design doc:** `docs/info/initial-project-design.md` §8 still describes
  RabbitMQ, polling, and "deleted after the response"; mark it or update it.
- [ ] **Unassigned sub-issues:** #45–#53 have no assignees.
- [x] **Docker smoke test** of Phase 1 (above).
