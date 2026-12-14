# Abuse protection and hardening: design

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-11 | 2026-12-11 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

Stream C of the [API epic overview](2026-12-09-api-epic-remaining-overview.md). Tracks parts of
[#46](https://github.com/LilConsul/convertly/issues/46), [#49](https://github.com/LilConsul/convertly/issues/49) and
[#52](https://github.com/LilConsul/convertly/issues/52), plus the stuck-conversion expiry that the
[browser-flow contract](2026-12-10-browser-flow-contract-design.md) left to this stream. The issue bodies are the
requirements; this document records what is in scope, the decisions taken on top of them, and what is left to the
builder.

The user asked for this spec to be written with the author's defaults, without a round of questions. Every number
and every choice below marked **(default)** is such a call: change it in review, not in code.

## Why

Streams A and B made the browser flow work end to end. Nothing yet stops one client from filling the disk, keeping
every worker busy, or flooding the API, and the worker runs untrusted files through real parsers as root, with
network access and no memory cap. Production also has no TLS, so the `Secure` session cookie is dropped on any real
host (#52's progress comment). This stream is what has to be true before the stack is reachable from the internet.

## Goals

- A client that sends too many requests gets `429` with `Retry-After` and `X-RateLimit-*` headers, per session and
  per IP; the IP cannot be spoofed with a header.
- A session cannot hold more than a fixed amount of storage or run more than a fixed number of conversions at once.
- An upload is refused with `503` before its body is read when the disk is too full to take it.
- A conversion cannot reach the network, cannot write outside its work directory and `/tmp`, cannot take the whole
  machine's memory or CPU, and cannot run forever, queued or running.
- A finished result can be shared through a link that works without the session and expires.
- Logs carry no tokens and no file names; a privacy page says what is stored, for how long, and what is logged.
- Production serves HTTPS (with HTTP/2) and the session cookie works on a real host.

## Non-goals

- Batch size limits: stream D. `/limits` gains the batch fields there.
- `/ready` reporting free disk and per-queue state, `/metrics`: stream E.
- Isolation between jobs (#49's own out-of-scope): workers share Redis and the storage volume.
- ClamAV, the in-memory dev broker, secrets (`secret:{conv_id}`): deferred in the overview.
- An API key checked at nginx for hosted demos (#52, optional): a browser cannot send it without a frontend change,
  and nothing needs it yet. Deferred.
- Running behind another TLS-terminating proxy (a cloud load balancer): the edge nginx is the edge. A howto note
  says which two lines change for that case; no compose variant for it.
- Automating certificate renewal: the howto documents certbot; the stack only mounts the files.
- Frontend screens for `429`, quota and share links. The frontend only gets regenerated types; showing these errors
  is frontend work after this lands.
- Migrating data: nothing is deployed. A dev volume owned by root is recreated (`docker volume rm`), see item 6.

## Anti-goals

- A rate limit or quota must never be bypassable by dropping the cookie: a request without a session is still
  counted by IP, and creating sessions is itself rate-limited.
- A refused upload (rate, quota, free space) leaves nothing stored and is refused before the body is read whenever
  `Content-Length` makes that possible.
- When Redis cannot be reached, rate-limited routes fail closed (`503` + `Retry-After`), never open.
- A share link must never reach a file other than the one result it was made for, never outlive that result, and
  never appear in a log.
- The sandbox must not break the CLI: the CLI on Windows or macOS runs the same `run_tool` without limits it cannot
  apply.

## Approaches

**Rate-limit algorithm: fixed window counters (chosen), sliding log, or GCRA.** A sliding log is exact but costs a
ZSET entry per request. GCRA is exact and small but harder to read and test, and its `X-RateLimit-Reset` is less
obvious. A fixed window is one `INCR` and one `PEXPIRE` per bucket, matches the `ratelimit:{scope}:{id}:{window}` key
already planned in `redis-keys.md`, and its only flaw (up to twice the limit across a window boundary) does not
matter at these numbers. Chosen: fixed window, one-minute windows.

**Where the check runs: ASGI middleware in the API plus `limit_req` in nginx (chosen, at the user's request), a
route dependency, or nginx alone.** nginx alone cannot see the session and answers with its own body. A dependency
on each route names its bucket next to the route, but a route that forgets it is unlimited. A pure ASGI middleware,
like `CsrfMiddleware`, covers every current and future route under `/api/`, refuses before a byte of the body is
read, and can resolve the session itself cheaply: the credential's signature is checked without Redis
(`sessions.service.verify`) and the owner is its hash. The bucket comes from the method and path, with a safe
default (every unknown `GET` is `read`, every other method `write`). nginx adds a coarse per-IP layer in front:
it stops a flood before it reaches Python, and caps concurrent connections (SSE, slow uploads), which a counter
per minute cannot. Its numbers sit well above the API's, so in normal use the API answers, with its headers and
error body; nginx is the backstop. Chosen: both.

**Share links: stateless signed token (chosen) or a `share:{token}` key in Redis.** A Redis key makes each link
revocable but adds a key, a TTL and a lookup. A signed token needs no state; it dies when it expires or when the
result is deleted or expires, which the download checks anyway. #52 asks for links that expire in about ten
minutes, so per-link revocation buys little. Chosen: signed token, not revocable on its own.

**Per-tool resource limits: a `prlimit` wrapper (chosen), `preexec_fn`, or cgroups.** The worker runs conversions in
threads (`asyncio.to_thread(run_job, ...)`), and `preexec_fn` is not safe in a process with threads. Per-job cgroups
need privileges the container should not have. `prlimit` (util-linux, in every Debian image) sets `RLIMIT_AS` and
`RLIMIT_CPU` on the program it execs, so `run_tool` only prefixes the argument list. Chosen: `prlimit`, Linux only.

**Storage quota: a counter kept by the Lua scripts (chosen) or a sum computed on each upload.** Summing walks
`files:owner:{owner}` and loads every record on every upload. The file reference is already taken and released in
exactly one place each (`take_file_fn.lua`, `release_file.lua`), so a counter there is exact and atomic. Chosen:
counter.

## Design

### 1. Rate limits (#52)

Two layers: the API's middleware (the real limits, per session and per IP, with headers and the standard error
body) and nginx in front (a per-IP backstop).

**API: `RateLimitMiddleware`.**

- New `common/ratelimit.py`: a pure ASGI middleware, installed after `RequestIdMiddleware` and `CsrfMiddleware` (so a
  refusal carries the request id, and a CSRF refusal is not counted), and one Lua script
  (`common/lua/rate_limit.lua`) that `INCR`s every key the request counts against, sets `PEXPIRE` on a new key, and
  returns each key's count and remaining time, so all buckets are checked in one round trip.
- The middleware decides the bucket from the method and path only, before routing, through one table in the module
  (the table below). A path not in the table falls to `read` for `GET`/`HEAD` and `write` for anything else, so a
  new route is limited without a change. `OPTIONS` is never counted. Paths outside `/api/` are ignored.
- The upload bucket is picked by path and, for `POST /conversions`, by a `multipart/form-data` `Content-Type`.
- It finds the session from the `convertly_session` cookie or `Authorization: Bearer`, checks the signature with
  `sessions.service.verify` (no Redis) and takes the owner from `owner_of`. A credential that fails the signature is
  counted by IP only; the route answers it `401` as today. Whether the session still exists in Redis is not checked
  here: an expired but well-signed token is counted against its owner hash for the one request that gets `401`.
- The `session` bucket: `POST /sessions` counts on the request. A session created by a state-changing request or
  `GET /session` is counted by `SessionDep` when it actually creates one (it calls the same Lua with the IP key),
  because only it knows a session was made.
- `429` is documented on every operation centrally by `openapi.install` (with the `X-RateLimit-*` response headers),
  not per route, since every route under `/api/v1` is limited except `health` and `ready`.
- Key: `ratelimit:{scope}:{id}:{bucket}:{window}` (`keys.ratelimit(...)`), `scope` = `ip` or `session`, `id` = the
  IP (IPv6 reduced to its `/64`) or the owner hash, `window` = epoch minute. TTL = the window. `redis-keys.md` §4
  changes from *planned* to built, with the bucket added.
- Buckets **(default)**, requests per minute; each setting is `RATE_LIMIT_<BUCKET>_PER_MINUTE`:

  | Bucket | Routes | Per session | Per IP |
  |---|---|---|---|
  | `session` | `POST /sessions`, and any request that creates a session (counted once, when it is created) | n/a | 10 |
  | `upload` | `POST /files`, one-shot `POST /conversions` | 30 | 60 |
  | `write` | JSON `POST /conversions`, `DELETE` routes, `POST .../share` | 60 | 120 |
  | `read` | every other `GET` under `/api/v1`, the SSE routes (per connection), shared downloads | 600 | 1200 |

  `health` and `ready` are not limited (probes). Per-IP numbers are double the session ones because a NAT or an
  office shares one IP.
- A request counts against its session's bucket (when it carries a valid credential) and its IP's bucket. The
  response's `X-RateLimit-Limit`, `X-RateLimit-Remaining` and `X-RateLimit-Reset` (seconds until the window ends)
  describe the bucket with the fewest requests left. Sent on success and on `429`.
- Over a limit: `429` with code `rate_limited` (new `ErrorCode`, new `RateLimitedHttpError`), `Retry-After` = seconds
  to the end of the window. The upload is refused before its body is read.
- `RATE_LIMITS_ENABLED` (default `true`) turns the whole thing off, for load tests and local scripts. Tests use it
  off by default and turn it on where they test limits.
- Redis down: the middleware answers `503 service_unavailable` with `Retry-After` itself, in the standard error body
  (it runs outside the exception handlers), without reading the body (fail closed).

**nginx: per-IP backstop.**

- In `default.conf.template` (both stacks): `limit_req_zone $binary_remote_addr zone=api:10m rate=${NGINX_API_RATE}`
  with `limit_req zone=api burst=${NGINX_API_BURST} nodelay` on `location /api/`, and a separate zone for the
  events location. `limit_conn_zone $binary_remote_addr zone=conn:10m` with `limit_conn conn ${NGINX_API_CONN}` on
  `/api/` and the events location. `/nginx-health`, `/api/v1/health` and the frontend are not limited.
- Defaults **(default)**: `NGINX_API_RATE=50r/s`, `NGINX_API_BURST=100`, `NGINX_API_CONN=50` (SSE tabs plus
  parallel uploads from one office). At least five times the API's per-IP `read` limit per second, so the API's
  limit is always hit first in normal use. Rendered from the environment by the existing `envsh` step, like
  `CLIENT_MAX_BODY_SIZE`; the compose files pass them with these defaults.
- `limit_req_status 429; limit_conn_status 429;` and an `error_page 429` location that returns the standard error
  body as JSON (`code` `rate_limited`, `trace` = nginx's `$request_id`, also sent as `X-Request-ID`) with
  `Retry-After: 1`. No `X-RateLimit-*` headers from nginx: those describe the API's buckets.
- nginx logs a refusal at `warn` with the client IP (its default for `limit_req`).
- **Client IP.** uvicorn takes the client from `X-Forwarded-For` with `FORWARDED_ALLOW_IPS="*"`, and nginx today sends
  `$proxy_add_x_forwarded_for`, which keeps whatever the client sent: anyone can pick their IP. nginx is the edge,
  so it sets `X-Forwarded-For $remote_addr` (overwrite, not append) in both stacks. The middleware reads the ASGI
  `scope["client"]`, which uvicorn's proxy-headers middleware (outside the app) has already set from that header.

### 2. Quotas (#52, #46)

- **Storage per session (default 2 GB, `SESSION_STORAGE_QUOTA`, ten uploads at the default size).** Counts the
  `size` of every unexpired file record of the session, uploads and results, shared blobs included (#46).
  - New key `quota:{owner}` (`HASH`, field `bytes`). `take_file_fn.lua` adds the file's size and extends the key's
    expiry to the file's `expires_at` (`PEXPIREAT ... GT`); `release_file.lua` subtracts it, never below 0. Both
    already know the owner, so every service (API upload, worker result, scheduler sweep, `DELETE`) keeps it exact.
  - The API checks before reading the body: `bytes + Content-Length > quota` is `413` with code
    `storage_quota_exceeded` (new `ErrorCode` and `StorageQuotaExceededHttpError`). Without `Content-Length` it
    checks `bytes + max_upload_size`. After streaming, `create_upload.lua` checks again atomically with the real
    size and refuses (the staged file is deleted, nothing stored); a dedup hit adds nothing and always passes.
  - Results are never refused: the worker cannot undo a finished conversion, so a result may push a session past
    the quota; the next upload is then refused until files expire or are deleted.
- **Active conversions per session (default 10, `MAX_ACTIVE_CONVERSIONS`).** Queued plus running.
  - New key `convs:active:{owner}` (`SET` of conversion ids). `create_conversion.lua` checks `SCARD` and adds the id;
    `SUCCEED`, `FINISH` and `CANCEL` (queued branch) remove it; `REQUEUE` keeps it. The create script first drops
    members whose `conv:{id}` is missing or finished, so a lost removal heals itself. Expiry: session TTL, renewed
    on create.
  - Over the limit: `429` with code `active_conversions_limit` (new) and `Retry-After` = `RETRY_AFTER_SECONDS`. A
    reuse hit and an idempotent replay create nothing and always pass.
- `GET /v1/limits` gains `session_storage_quota` and `max_active_conversions`. The session's current usage is
  **(default)** added to `GET /v1/session` as `storage_used` and `active_conversions`, so the frontend can show it.

### 3. Free-space check (#46)

- Before an upload's body is read (`POST /files`, one-shot `POST /conversions`): `storage.free_space()` minus the
  expected size (`Content-Length`, else `max_upload_size`) below `MIN_FREE_SPACE` (default 1 GB) is `503` with code
  `storage_full` (new `ErrorCode`, subclass of `ServiceUnavailableHttpError`) and the usual `Retry-After`. Logged at
  `warning` with the free bytes.
- The call runs in a thread (`in_storage`). No caching: `statvfs` is cheap next to an upload.
- The worker does not check: a full disk while writing a result is an `OSError`, which already fails the
  conversion and is retried.

### 4. Worker sandbox (#49)

**Images and users.**
- The API, worker and scheduler images each create user `convertly` with UID/GID **10001** and run as it (`USER`).
  All three write to the shared `/data` volume, so they share the UID. Each image creates `/data` owned by 10001:
  Docker copies that ownership into an empty named volume on first mount. An existing dev volume owned by root
  is recreated; the howto (item 7) says so.
- `PYTHONDONTWRITEBYTECODE=1`; the venv is compiled at build time already (`UV_COMPILE_BYTECODE=1`).

**Read-only root filesystem (worker only).**
- `read_only: true` on `worker` and `worker-slow`, with `tmpfs: /tmp` (size 1 GB fast, 2 GB slow **(default)**,
  `WORKER_TMPFS_SIZE` / `WORKER_SLOW_TMPFS_SIZE`). Work directories stay on `/data` (`work/<conv id>`), as today.
  `HOME=/tmp/home` in the image. The API and scheduler keep a writable root (not asked by #49; can follow).
- Each `run_tool` call gets a fresh `HOME` and `TMPDIR` under its working directory (created before, removed after),
  so LibreOffice and pandoc never share a profile (#49 task 5). On Windows it sets only `TMP`/`TEMP`.

**Network.**
- Two networks in both compose files: `edge` (nginx, api) and `internal` with `internal: true` (api, scheduler,
  worker, worker-slow, redis). Docker gives an internal network no route out, so the worker reaches Redis and
  nothing else. The dev stack keeps Vite and the frontend on `edge`.

**CPU and memory.**
- `deploy.resources.limits` on the workers **(default)**: fast 2 CPUs / 2 GB, slow 4 CPUs / 4 GB
  (`WORKER_CPUS`, `WORKER_MEMORY`, `WORKER_SLOW_CPUS`, `WORKER_SLOW_MEMORY` in `.env.example`); `pids_limit: 512`.
- Per external program: `run_tool` prefixes `prlimit --as=<bytes> --cpu=<seconds> --` when
  `CONVERTLY_TOOL_MEMORY_LIMIT` is set and the platform is Linux. `--cpu` is the tool timeout. New core setting,
  default unset (the CLI runs without it); the compose files set it to 1 GB (fast) and 2 GB (slow). A tool killed
  by the limit fails the conversion with `conversion_failed` and a message naming the memory limit, not a raw
  signal number.
- Known limit, accepted: Python converters (Pillow) run inside the worker process, so `RLIMIT_AS` does not cover
  them. Their guards are the core's pixel and size caps; the container's memory limit is the backstop, and an
  OOM-killed worker restarts and its jobs go through the existing recovery (a job that kills the worker every time
  fails after `JOB_MAX_ATTEMPTS`).

**Timeouts.**
- **Running:** `CONVERSION_TIMEOUT_SECONDS` (default 900) covers the whole conversion, not one tool. The worker
  arms a deadline next to the cancel watcher; at the deadline it sets the same `cancelled` event, so `run_tool`
  kills the running tree, and the conversion finishes `failed` with code `timeout` (not `cancelled`). If `run_job`
  does not return within a 30 s grace (a Python converter stuck in C code), the worker finishes the conversion
  `failed`/`timeout` anyway, logs an error, and leaves the thread; the memory limit is the backstop for a thread
  that never ends. Must be at least `CONVERTLY_TOOL_TIMEOUT_SECONDS` (validated in `Settings`).
- **Queued:** the scheduler fails conversions still `not_started` `QUEUE_TIMEOUT_SECONDS` (default 86400) after
  `created_at` with code `timeout` and message "waited too long in the queue", through the existing dispatcher
  `_fail` path (`FINISH`), during its cleanup pass. This closes the open item from the browser-flow spec and frees
  the slot in `convs:active:{owner}` and the file pins.

**Checking the limits hold.** A script `src/backend/worker/sandbox_check.py` run inside the built worker image by
`make sandbox-check` (compose `run` with the prod service settings) asserts: a TCP connect out fails; writing to `/`
and `/app` fails; `/data/work` and `/tmp` are writable; `id -u` is 10001; `run_tool` of a program that allocates past
the memory limit fails with the memory message; `run_tool` of `sleep` past the timeout fails with `timeout`. CI runs
it in the `[Docker] Build worker` job after the build. Worker tests (non-Docker) cover the deadline, the grace path
and the queue timeout with fakes.

### 5. Share links (#52)

- `POST /v1/conversions/{id}/share` (`operationId` `share_conversion`, `SessionDep`, bucket `write`), optional body
  `{ttl_seconds}` (60 to 86400, default `SHARE_LINK_TTL_SECONDS` = 600). Only a `succeeded` conversion of the
  session: another session's or a missing one is `404`; one not succeeded is `409` with code `result_not_ready`
  (new). The link's expiry is the smaller of now + ttl and the result's `expires_at`.
- Response `201` `ShareOut {url, expires_at}`; `url` is the path `/api/v1/shared/{token}`.
- Token: `base64url(conv_id . expires_at_ms) . base64url(HMAC-SHA256)`, keyed with a key derived from
  `SESSION_SECRET` for this purpose (`HMAC(secret, "share-link")`), so a session token can never pass as a share
  token or the other way round.
- `GET /v1/shared/{token}` (`download_shared`): no session, never sets a cookie, bucket `read` by IP. A bad
  signature, an expired token, or a conversion or result that is gone is `404` (one answer for all). Otherwise it
  streams the result exactly like `GET /files/{id}/content` (same `Content-Disposition`, `ETag`, `304`, Range),
  plus `Referrer-Policy: no-referrer` and `Cache-Control: private, no-store`. The download code moves to a shared
  function both routes call.
- Not revocable on its own: deleting the result file or letting it expire kills every link to it.
- Masking: nginx gets a `map` on `$request_uri` that replaces the token with `***` in a `log_format` used for
  access logs; the API's uvicorn access log gets a logging filter that does the same for `/shared/` paths.

### 6. Logs and privacy (#52)

- Audit (builder) of every log call in api, worker, scheduler: no session tokens, no share tokens, no
  `Authorization` or `Cookie` values, no file names (log the file id). A test captures logs over a full
  upload → convert → share → download flow and asserts none of the token, the file name or the cookie appears.
- `docs/info/privacy.md` (header table, `Status: Current`): what is stored (uploads, results, conversion metadata,
  session hash), for how long (`FILE_TTL_SECONDS`, 24 h; sessions 7 days from last use; rate-limit counters one
  minute), that image conversion strips EXIF by default (true today for the image converter; the page names which
  converters do), that result reuse never crosses sessions, what is logged (request id, method, path with tokens
  masked, status, client IP in the nginx log) and that IPs are kept only in logs and in one-minute counters.
  `keep_days` and `delete_after_download` are not built; the page does not mention them.

### 7. TLS in production (#52, #50)

- The nginx `prod` stage listens on 443 with `ssl` and `http2`, certificate and key from mounted files
  (`TLS_CERT_FILE`, `TLS_KEY_FILE` in `.env`, mounted read-only at `/etc/nginx/tls/`; `docker-compose.prod.yml`
  refuses to start without them, like `SESSION_SECRET`). TLS 1.2 and 1.3 only, Mozilla "intermediate" ciphers,
  `Strict-Transport-Security: max-age=31536000` **(default, no `includeSubDomains`)**.
- Port 80 in prod only serves `/.well-known/acme-challenge/` from a mounted webroot and redirects everything else
  to HTTPS (`301`). The dev stack stays plain HTTP on 80 with `COOKIE_SECURE=false`.
- `X-Forwarded-Proto` is `https` from nginx; the API trusts it as today.
- New `docs/howto/deploy-tls.md`: getting a certificate with certbot (webroot), the two env vars, renewal by cron
  plus `nginx -s reload`, a self-signed certificate for a local prod test, the volume note from item 4, and the
  two lines to change behind another TLS proxy.

## Settings

New, all in `convertly_core.settings` (services) or `core_settings` (engine) and in `.env.example`:

| Setting | Default | Read by |
|---|---|---|
| `RATE_LIMITS_ENABLED` | `true` | API |
| `RATE_LIMIT_SESSION_PER_MINUTE`, `..._UPLOAD_...`, `..._WRITE_...`, `..._READ_...` | per-session numbers above; per-IP is double | API |
| `SESSION_STORAGE_QUOTA` | 2000000000 | API |
| `MAX_ACTIVE_CONVERSIONS` | 10 | API |
| `MIN_FREE_SPACE` | 1000000000 | API |
| `CONVERSION_TIMEOUT_SECONDS` | 900 | worker |
| `QUEUE_TIMEOUT_SECONDS` | 86400 | scheduler |
| `SHARE_LINK_TTL_SECONDS` | 600 | API |
| `CONVERTLY_TOOL_MEMORY_LIMIT` | unset | engine (worker sets it) |
| compose only: `WORKER_CPUS`, `WORKER_MEMORY`, `WORKER_SLOW_CPUS`, `WORKER_SLOW_MEMORY`, `WORKER_TMPFS_SIZE`, `WORKER_SLOW_TMPFS_SIZE`, `TLS_CERT_FILE`, `TLS_KEY_FILE` | see items 4, 7 | compose |
| `NGINX_API_RATE`, `NGINX_API_BURST`, `NGINX_API_CONN` | `50r/s`, `100`, `50` | nginx (compose passes them) |

The per-IP limit is a fixed multiple (2) of the session one, not a separate setting **(default)**.

## Contract changes

New `ErrorCode`s (a breaking change, so the commit is marked `!`): `rate_limited`, `storage_quota_exceeded`,
`active_conversions_limit`, `storage_full`, `result_not_ready`. New routes `share_conversion` and `download_shared`.
`LimitsOut` and `SessionOut` gain fields. Every limited route documents `429` and the `X-RateLimit-*` headers;
upload routes document `413 storage_quota_exceeded` and `503 storage_full`. `make api-types` output is committed.

## Testing

API tests (in-process, fakeredis) at least:

- Rate limits: under and over each bucket; headers on success and `429`; session and IP counted separately; a
  request without a session still counted by IP; a forged credential counted by IP only; a new window resets;
  upload refused before the body is read; the bucket table (multipart `POST /conversions` is `upload`, an unknown
  `GET` is `read`, an unknown `PUT` is `write`, `OPTIONS` and `health` not counted); a CSRF refusal not counted;
  a session created by `SessionDep` counted in `session`; disabled setting; Redis error → `503` in the standard body.
- OpenAPI: every operation but `health` and `ready` documents `429` with the `X-RateLimit-*` headers.
- nginx (in `make sandbox-check`'s sibling, a compose-run smoke script, or a documented manual check, builder's
  call): a burst past `NGINX_API_BURST` gets `429` with the JSON body; a client-sent `X-Forwarded-For` does not
  change the IP the API counts.
- Storage quota: `Content-Length` over → `413` with nothing read; over after streaming → `413`, nothing stored, no
  blob reference; dedup hit passes; release (DELETE, sweep) lowers the counter, never below 0; a result over the
  quota is stored.
- Active conversions: the 11th submit → `429`; finishing, failing, cancelling frees a slot; a requeue keeps it; a
  stale member is pruned; reuse hit and idempotent replay pass.
- Free space: below `MIN_FREE_SPACE` → `503 storage_full` before the body is read.
- Share: create, download, `304`, Range; expired, tampered, other-purpose (session) token → `404`; not succeeded →
  `409`; other session → `404`; expiry capped at the result's; no cookie set.
- Logs: the capture test from item 6.

Worker and scheduler tests: whole-conversion deadline → `failed`/`timeout`; the grace path; queue timeout fails a
waiting conversion and frees its pin and active slot; `run_tool` builds the `prlimit` prefix on Linux only and sets a
fresh `HOME`/`TMPDIR`. Container checks: `make sandbox-check` (item 4).

`make check` passes; `make sandbox-check` passes against the built prod worker image.

## Left to the builder

- Splitting into plans. Suggested: plan 1 = the API side of items 1–3 and 5–6 (middleware, quotas, free space,
  share links, log audit, privacy page); plan 2 = everything in nginx and compose (item 1's nginx layer and
  `X-Forwarded-For`, item 5's log masking map, items 4 and 7). They touch different files and can run in parallel.
- Module and class names within the domain layout (`common/ratelimit.py` is a suggestion; share links may get their
  own `shares/` domain).
- How the bucket table matches paths (prefix list or compiled patterns), as long as unknown paths take the defaults.
- How the nginx `429` JSON body is produced (`return 429 '<json>'` in a named location, or a static file).
- The exact nginx `map` for masking and the TLS cipher list text.
- Whether `sandbox_check.py` runs through `docker compose run` or `docker run` with the same options.
- Tool memory numbers per converter once the #22 converters (LibreOffice, ffmpeg) land; LibreOffice may need more
  address space than 1 GB.
