# API and worker epic (#44): what is left

Audit of epic [#44](https://github.com/LilConsul/convertly/issues/44) and its sub-issues on 2026-12-09, against the
code on `yehor/fixes-backend` (not merged yet). Every "done" item in the issue comments was checked in the code;
the comments are accurate apart from the notes in [Issue hygiene](#issue-hygiene).

This is an overview, not a spec. It groups the remaining work into streams, then proposes how many specs and
iterations to cut it into.

## Where the epic stands

| Issue | Built | Left (size) |
|---|---|---|
| [#45](https://github.com/LilConsul/convertly/issues/45) Foundation | `/api/v1`, error body, 400 not 422, request id, health/ready/limits | polish: 301, 414, storage 503, OpenAPI ids/examples, JSON logs, `/converters`, `/formats` filters (M overall) |
| [#46](https://github.com/LilConsul/convertly/issues/46) Files | streaming upload, sha256 dedup, blobs, pins, expiry, Range/ETag | `GET /files?sha256=`, `Content-Digest`, 304, free-space 503, quota, `keep_days`, `delete_after_download`, S3-ready interface (M–L) |
| [#47](https://github.com/LilConsul/convertly/issues/47) Conversions | 202 lifecycle, cancel, idempotency, reuse, fast/slow routing, fair dispatch | multipart one-shot submit, list pagination, result TTL from finish, `report`, ETA, `/v1/queue`, preview, webhook (M–L) |
| [#48](https://github.com/LilConsul/convertly/issues/48) Worker | stream broker, CAS scripts, heartbeat, recovery, retries, shutdown | `/metrics`, error `trace`, secrets, in-memory dev broker, real-stack acceptance (M–L) |
| [#49](https://github.com/LilConsul/convertly/issues/49) Sandboxing | only per-tool timeout, pixel and size caps (from core) | non-root, read-only fs, no egress, CPU/RAM caps, rlimits, whole-job timeout (M) |
| [#50](https://github.com/LilConsul/convertly/issues/50) Progress | core hook, CLI bar, polling fields | worker events to streams, SSE endpoints, shared reader, nginx (L) |
| [#51](https://github.com/LilConsul/convertly/issues/51) Batches | keys designed only | everything (L) |
| [#52](https://github.com/LilConsul/convertly/issues/52) Access | signed sessions, owner isolation | CSRF, rate limits, quotas, share links, TLS, privacy page (M–L) |
| [#53](https://github.com/LilConsul/convertly/issues/53) Testing | two in-process integration tests, OpenAPI drift check | fuzzing, real-stack e2e, chaos, load (L) |
| [#72](https://github.com/LilConsul/convertly/issues/72) Worker settings | everything | one decision, `.env.example` header (S) |

The epic's "Done when" is blocked mainly on the frontend flow: the frontend calls only health, formats and limits.
Its upload/convert/download issues ([#61](https://github.com/LilConsul/convertly/issues/61),
[#62](https://github.com/LilConsul/convertly/issues/62), [#63](https://github.com/LilConsul/convertly/issues/63),
[#64](https://github.com/LilConsul/convertly/issues/64), under epic [#65](https://github.com/LilConsul/convertly/issues/65))
wait on two backend gaps: SSE progress (#50) and `GET /files?sha256=` with `Content-Digest` (#46).

## Remaining work by stream

The streams cut across issues; each item links where it is tracked.

### A. Live progress (critical path for the frontend)

- Worker passes a throttled `progress=` to `run_job` and writes `conv:{id}` + XADD to `conv:{id}:events` and
  `session:{owner}:events` (250 ms / 1 %, stage changes and terminal events unthrottled). #50, M
- Terminal `done` event from every finish path (worker SUCCEED/FINISH, scheduler recovery, API cancel), inside the
  existing Lua scripts. #50, M
- Scheduler `queued` events with `queue_position`. #50, S
- `GET /v1/events` and `GET /v1/conversions/{id}/events`: snapshot, `Last-Event-ID` via XRANGE, 15 s ping,
  closes after terminal event. #50, L
- One shared XREAD BLOCK reader per API process fanning out to asyncio queues. #50, L
- nginx: `events` location with buffering off and a 1 h read timeout. #50, S
- `redis-keys.md` §8: flip the streams to built.

### B. Browser-flow contract (unblocks #61–#63)

- `GET /v1/files?sha256=` and `Content-Digest` + `400 digest_mismatch`. #46, S+S
- CSRF: require a custom header on POST/DELETE; frontend sends it. #52, S
- OpenAPI polish **before** the frontend builds on generated names: operationIds, examples, 400/404 on every
  route, Range/206/ETag documented. #45/#46, M
- 304 on `If-None-Match`. #46, S
- Storage `OSError` → 503 + `Retry-After`. #45, S
- Result TTL counted from finish, not submit. #47, S
- Error `trace` stored with a failed conversion. #48, S
- List pagination and filters on `GET /conversions`. #47, S–M
- Multipart one-shot submit (file + target in one request), per #47's acceptance line. #47, M — optional for the
  frontend, which can do upload then submit.

### C. Abuse protection and hardening

- Rate limits (`ratelimit:*`, `X-RateLimit-*`, 429, fail-closed 503). #52, M
- Quotas: concurrent conversions, storage per session (413 + code). #52/#46, M
- Free-space check with 503 before accepting an upload. #46, S
- Worker sandbox: non-root, `read_only` + tmpfs, internal network without egress, `deploy.resources`, `RLIMIT_AS`
  via `preexec_fn`, whole-conversion timeout, a test that limits hold. #49, M
- Share links (`POST /conversions/{id}/share`, anonymous download, token masked in access log). #52, M
- Log hygiene audit, privacy page in `docs/`. #52, S
- Prod TLS in nginx (also gives HTTP/2 for SSE). #52/#50, M

### D. Batches

- `batches/` domain: POST from `file_ids` with per-item overrides, via #47's `_create`. #51, L
- Zip input with safe extraction (zip-slip, bombs, symlinks, per-entry errors). #51, M–L
- Status with counts and combined progress, paginated items. #51, M
- Streamed archive download. #51, M
- `batches/{id}/events` SSE (needs stream A). #51/#50, M
- DELETE cancels remaining items. #51, S–M
- Batch limits in `/v1/limits`; multi-target `POST /conversions` creates a batch. #51/#47/#45, S

### E. Discovery and operations

- `GET /v1/converters` and `/converters/{name}` with the options JSON schema (frontend option forms). #45, M
- `/formats?source=&target=&group=`. #45, S
- `/limits` gains pages, duration, batch size, quotas. #45, M (after C and D)
- `/ready` per queue + free disk. #45, S
- `/metrics` with `metrics:{name}` counters. #48, L
- `GET /v1/queue`, `queue.estimated_start`, `result.report`. #47, M each
- Structured JSON logs, `more_info` error pages. #45, S–M

### F. Testing (#53)

- schemathesis contract fuzzing as a CI job. M — can start once B lands.
- Real-stack e2e (API + worker + scheduler + Redis): upload → convert → SSE → download, cancel, isolation. L
- Chaos scripts: kill worker mid-job, stop Redis, fill disk. M–L
- Load tests and numbers in docs. M
- Acceptance runs that #48 asks for (Redis restart, second scheduler, killed worker).

### Deferred or stretch

Preview/SSIM (#47), webhook (#47), tus (#46), S3 storage interface (#46), ClamAV (#49), in-memory dev broker (#48),
secrets `secret:{conv_id}` (#48 → #26), generated Python client (#53, waits for `--remote` in #43), per-converter
progress numbers and LibreOffice profile isolation (wait for the #22 converters).

## Decisions needed before specs

1. Stage vocabulary for progress: expose core's raw `start/decode/encode/done`, or map to
   `queued/converting/packaging/succeeded/failed/cancelled`? (#50)
2. Hash + stream written atomically in Lua, or best-effort? Stream MAXLEN/TTL numbers. (#50)
3. CSRF header name; is `POST /sessions` exempt? (#52)
4. operationId naming convention (it renames frontend types). (#45)
5. Rate-limit numbers, windows, per-IP vs per-session. (#52)
6. Share links: stateless HMAC or `secret:` key; revocable? (#52)
7. Batches: counts kept by worker scripts or computed on read; zip extraction in the API or as a job; batch TTL. (#51)
8. Which UID owns the shared volume; read-only fs with the uv venv. (#49)
9. Does e2e/chaos run on every PR (Docker in CI) or nightly? (#53)
10. Keep or drop: in-memory dev broker (#48), `--concurrency` flag (#48), separate slow-worker shutdown (#72).
11. Where `more_info` error pages live. (#45)

## Issue hygiene

Small fixes to issue text, no code:

- #43 still lists `--remote` as an open task; #53's comment says it was dropped. One of them is wrong.
- #53 body still has the generated client and its "fails CI" acceptance line, which the comment defers.
- #48 says "a running job renews its lease"; liveness is the worker heartbeat plus `current_jobs`.
- #49 implies timeouts are missing; per-tool timeouts exist.
- #47 body is stale on DELETE, the `converting` stage and secrets (the comment already says so).
- #50 comment omits that `queue_position` is already written and exposed by polling.
- #46 comment omits that the 24 h TTL default is done; the interface method is `save_file`, not `save_stream`.
- #52 lists `/v1/converters` and `/v1/queue` as public reads; neither exists yet (stream E).
- #72 can close once decision 10 is made.
- #45–#53 have no assignees.

Repo docs, carried over from the old phased epic plan:

- `docs/info/initial-project-design.md` §8 still describes RabbitMQ, polling and "deleted after the response";
  mark it `Outdated` or update it to the Redis Streams, SSE and expiry design that was built.

## Proposed split: specs and iterations

One global spec for all of this would be too broad: ten issues, eleven open decisions, and parts that can ship
months apart. This overview plays the "global" role; each stream gets its own spec, and each spec one plan
(two for the large ones).

| Iteration | Spec | Covers | Why this order |
|---|---|---|---|
| 0 | none | merge `yehor/fixes-backend`; close #72; fix issue text | clean base |
| 1 | **Live progress over SSE** | stream A | the frontend's critical path; biggest single piece |
| 1 | **Browser-flow contract** | stream B | unblocks #61–#63; ids must settle before the frontend generates code against them. Runs in parallel with the SSE spec (different files) |
| 2 | **Abuse protection and sandboxing** | stream C | needed before anything is public; two plans: API side (#52, #46 quota) and container side (#49) |
| 3 | **Batches** | stream D | needs SSE from iteration 1 |
| 4 | **Discovery and operations** | stream E | `/limits` and `/queue` need C and D; `/converters` could move earlier if the frontend option forms need it |
| 1→4 | **API testing** | stream F | fuzzing job after iteration 1; e2e and chaos last, they close the epic's "Done when" |

That is six specs, about eight plans. After iteration 1 the frontend flow (#61–#64) can finish, which meets the
epic's main "Done when" line; iterations 2–4 close the remaining sub-issues.
