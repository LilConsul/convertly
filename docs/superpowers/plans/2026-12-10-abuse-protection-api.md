# Abuse protection, API side: implementation plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-11 | 2026-12-11 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Per-session and per-IP rate limits, storage and active-conversion quotas, a free-space check, share links and log hygiene in the API, as items 1–3, 5 and 6 of the spec describe (API side only).

**Architecture:** A pure ASGI `RateLimitMiddleware` (like `CsrfMiddleware`) counts every `/api/` request in Redis fixed-window counters through one Lua script. Quotas live in the Lua scripts that already take and release file references and create and finish conversions, so every service keeps them exact. Share links are stateless HMAC tokens checked by a new public download route.

**Tech Stack:** Python 3.14, FastAPI/Starlette (pure ASGI middleware), Redis Lua via `redis.asyncio`, fakeredis in tests, pytest + xdist.

**Spec:** [`docs/superpowers/specs/2026-12-10-abuse-protection-hardening-design.md`](../specs/2026-12-10-abuse-protection-hardening-design.md)

The companion plan [`2026-12-10-abuse-protection-infra.md`](2026-12-10-abuse-protection-infra.md) does nginx, compose, the sandbox, timeouts and TLS. Both touch `convertly_core/settings.py` and `.env.example` (different blocks); whichever merges second rebases.

## Global Constraints

- Follow `src/backend/AGENTS.md`: domain layout (router / service / repository / schemas), settings imported as `from convertly_core.settings import settings` (never a dependency), every error a `...HttpError` subclass with fixed status, code and default message, Lua only in `.lua` files, key names only from `convertly_core.infra.keys`, every key change in `docs/info/redis-keys.md` in the same commit.
- New `ErrorCode`s, exactly: `rate_limited` (429), `storage_quota_exceeded` (413), `active_conversions_limit` (429), `storage_full` (503), `result_not_ready` (409). Adding codes is breaking: the commit that adds the first one uses `feat(shared)!:`.
- New settings in `Settings` and `.env.example`: `RATE_LIMITS_ENABLED=true`, `RATE_LIMIT_SESSION_PER_MINUTE=10` (IP only), `RATE_LIMIT_UPLOAD_PER_MINUTE=30`, `RATE_LIMIT_WRITE_PER_MINUTE=60`, `RATE_LIMIT_READ_PER_MINUTE=600`, `SESSION_STORAGE_QUOTA=2000000000`, `MAX_ACTIVE_CONVERSIONS=10`, `MIN_FREE_SPACE=1000000000`, `SHARE_LINK_TTL_SECONDS=600`. Per-IP limits are 2 x the session number; `session` bucket is per-IP only, 10/min.
- Rate-limit window: 60 s, key `ratelimit:{scope}:{id}:{bucket}:{window}` (`scope` = `ip` | `session`, `window` = epoch minute), IPv6 reduced to its `/64`.
- Not limited: `/api/v1/health`, `/api/v1/ready`, `OPTIONS`, paths outside `/api/`.
- API test `settings` fixture sets `rate_limits_enabled=False`; tests of limits turn it on.
- Every refusal before an upload (rate, quota, free space) happens before a byte of the body is read; tests prove it with an exploding body generator, as `test_csrf.py::test_refusal_reads_no_body` does.
- `make check` passes and `make api-types` output (`docs/openapi.json`, `src/frontend/src/lib/api/schema.d.ts`) is committed with the change that alters the schema.
- LF line endings, UTF-8; Conventional Commits with scope `be` or `shared`.

## Review Focus

- A client with a cookie whose signature is broken: counted by IP only, then `401` from the route; must never `500` in the middleware. → Task 1 test `test_forged_cookie_counted_by_ip`.
- A request with neither `Content-Length` nor a chunked body size (chunked upload): quota and free-space pre-checks use `max_upload_size`, the post-stream quota check still applies. → Task 3 test `test_chunked_upload_over_quota_after_stream`, Task 5 test `test_chunked_upload_uses_max_size`.
- Counter drift: a file released twice (scheduler sweep racing `DELETE`) must not drive `quota:{owner}` negative. → Task 3 test `test_release_never_below_zero`.
- A share link for a result that was deleted after the link was made: `404`, not `500` from a missing blob. → Task 6 test `test_shared_after_result_deleted`.
- IPv6 clients on one `/64` share a bucket; IPv4-mapped IPv6 (`::ffff:1.2.3.4`) is treated as the IPv4 address. → Task 1 test `test_ip_key_normalisation`.

---

### Task 1: Rate-limit middleware

**Files:**
- Create: `api/convertly_api/common/ratelimit.py`, `api/convertly_api/common/lua/rate_limit.lua`, `api/tests/common/test_ratelimit.py`
- Modify: `core/convertly_core/infra/keys.py`, `core/convertly_core/settings.py`, `.env.example`, `api/convertly_api/common/errors.py`, `api/convertly_api/main.py`, `api/tests/conftest.py`, `docs/info/redis-keys.md` (§4: `ratelimit:` built, with `bucket`)

(paths under `src/backend/` unless they start with `.env` or `docs/`)

**Interfaces:**
- Produces:
  - `keys.ratelimit(scope: Literal["ip", "session"], ident: str, bucket: str, window: int) -> str`
  - `type Bucket = Literal["session", "upload", "write", "read"]` in `common/ratelimit.py`
  - `def bucket_of(method: str, path: str, content_type: str) -> Bucket | None` (None = not limited)
  - `def client_key(host: str | None) -> str` (IPv6 → `/64` prefix string, IPv4-mapped → IPv4, None → `"unknown"`)
  - `async def hit(redis: Redis, buckets: Sequence[tuple[str, int]], *, now_ms: int) -> Verdict` where each pair is `(key, limit)`; `@dataclass(frozen=True, slots=True) class Verdict: allowed: bool; limit: int; remaining: int; reset_seconds: int` describing the bucket with the fewest left
  - `def limit_for(bucket: Bucket, scope: Literal["ip", "session"]) -> int` (reads `settings`)
  - `class RateLimitMiddleware` (pure ASGI, `__init__(self, app: ASGIApp)`; Redis is `scope["app"].state.redis`, the lifespan's client, like `deps.get_redis`)
  - `RateLimitedHttpError(ApiError)`: `429`, `rate_limited`, message "Too many requests; slow down.", takes `retry_after: int`
- Consumes: `sessions.service.verify`, `owner_of`; `common.cookies.COOKIE_NAME`, `bearer_token`; `errors.error_response`, `RETRY_AFTER_SECONDS`, `ServiceUnavailableHttpError`

- [ ] **Step 1: Write failing tests** in `api/tests/common/test_ratelimit.py` (fixture `limited` = `client` with `use_settings(settings.model_copy(update={"rate_limits_enabled": True, "rate_limit_read_per_minute": 3, "rate_limit_upload_per_minute": 2}))`):

```python
@pytest.mark.parametrize(("method", "path", "ctype", "bucket"), [
    ("POST", "/api/v1/sessions", "", "session"),
    ("POST", "/api/v1/files", "multipart/form-data; boundary=x", "upload"),
    ("POST", "/api/v1/conversions", "multipart/form-data; boundary=x", "upload"),
    ("POST", "/api/v1/conversions", "application/json", "write"),
    ("DELETE", "/api/v1/files/abc", "", "write"),
    ("PUT", "/api/v1/anything", "", "write"),
    ("GET", "/api/v1/conversions", "", "read"),
    ("GET", "/api/v1/unknown", "", "read"),
    ("GET", "/api/v1/health", "", None),
    ("GET", "/api/v1/ready", "", None),
    ("OPTIONS", "/api/v1/files", "", None),
    ("GET", "/assets/app.js", "", None),
])
def test_bucket_of(method, path, ctype, bucket):
    assert bucket_of(method, path, ctype) == bucket

def test_ip_key_normalisation():
    assert client_key("2001:db8:1:2:aaaa::1") == client_key("2001:db8:1:2:bbbb::9")
    assert client_key("::ffff:10.0.0.1") == "10.0.0.1"
    assert client_key(None) == "unknown"

def test_headers_on_success(limited):
    r = limited.get("/api/v1/formats")
    assert r.headers["X-RateLimit-Limit"] == "3"
    assert r.headers["X-RateLimit-Remaining"] == "2"
    assert 0 < int(r.headers["X-RateLimit-Reset"]) <= 60

def test_over_limit_is_429(limited):
    for _ in range(3): limited.get("/api/v1/formats")
    r = limited.get("/api/v1/formats")
    assert r.status_code == 429
    assert r.json()["errors"][0]["code"] == "rate_limited"
    assert int(r.headers["Retry-After"]) == int(r.headers["X-RateLimit-Reset"])
    assert r.headers["X-RateLimit-Remaining"] == "0"

def test_upload_refused_before_body(limited): ...  # 2 uploads, 3rd with exploding body -> 429, body never read
def test_session_and_ip_counted_separately(limited): ...  # two sessions from one IP: each session's read count independent, IP count (limit 6) is the sum
def test_request_without_session_counted_by_ip(limited): ...  # 6 anonymous GETs pass (IP limit 2x3), 7th -> 429
def test_forged_cookie_counted_by_ip(limited): ...  # cookie "x.y": counted, route answers 401, never 500
def test_new_window_resets(limited, monkeypatch): ...  # patch ratelimit.now_ms forward 60_000 -> allowed again
def test_csrf_refusal_not_counted(limited): ...  # cookie POST without X-Requested-With -> 403, counter unchanged
def test_disabled_by_setting(client): ...  # default fixture: no X-RateLimit-* headers, no 429
def test_redis_down_is_503(limited, redis_down):
    r = limited.get("/api/v1/formats")
    assert r.status_code == 503
    assert r.json()["errors"][0]["code"] == "service_unavailable"
    assert r.headers["Retry-After"] == "5"
```

- [ ] **Step 2: Run** `uv run pytest api/tests/common/test_ratelimit.py -n 0` — expected: FAIL (`ImportError: convertly_api.common.ratelimit`).

- [ ] **Step 3: Add settings, key and error.** `Settings` fields as in Global Constraints (`Field(gt=0)` on the numbers); `keys.ratelimit`; `ErrorCode.RATE_LIMITED` and `RateLimitedHttpError` whose `__init__(self, retry_after: int, headers: Mapping[str, str] | None = None)` puts `Retry-After` in the headers; `.env.example` gets a `# --- Abuse protection ---` block with one comment line per setting.

- [ ] **Step 4: Write `rate_limit.lua`.** KEYS: the bucket keys; ARGV: their limits, then the window length in ms. For each key: `INCR`; on result 1 `PEXPIRE` to the window; return a flat list `{count, pttl, ...}`. Python picks the verdict: `allowed` = every count ≤ its limit; the reported bucket is the one with the smallest `limit - count` (ties: smaller limit); `reset_seconds` = ceil(pttl / 1000), at least 1.

- [ ] **Step 5: Implement `common/ratelimit.py`.** The middleware, for `scope["type"] == "http"` with `settings.rate_limits_enabled` and `bucket_of(...) is not None`: takes `client_key(scope["client"][0])`; finds the credential exactly as `CsrfMiddleware` reads headers (bearer wins over cookie), `verify` with the session secret, and if valid adds the `session` scope key; skips the session scope for bucket `session`. Calls `hit`; on `RedisError`/`OSError` answers `error_response(503, ServiceUnavailableHttpError().errors, {"Retry-After": "5"})`; on refusal answers the `429` error response with `X-RateLimit-*` and `Retry-After`; otherwise wraps `send` to add the three `X-RateLimit-*` headers to `http.response.start`. Never reads the body. Redis is `scope["app"].state.redis`.

- [ ] **Step 6: Install** in `create_app`: `application.add_middleware(RateLimitMiddleware, ...)` added **before** `CsrfMiddleware` in code (so it runs after CSRF, a CSRF refusal is not counted), inside CORS and `RequestIdMiddleware`. Add `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset` to CORS `expose_headers`. In `api/tests/conftest.py`'s `client` fixture, also `monkeypatch.setattr(main, "redis_client", lambda _config: make_redis(redis_server))`, so `app.state.redis` (which the middleware uses) is the same fake server the dependency override serves; set `rate_limits_enabled=False` in the `settings` fixture.

- [ ] **Step 7: Run** `uv run pytest api/tests -n auto` — expected: all PASS, including the untouched suites.

- [ ] **Step 8: Update `redis-keys.md` §4** (`ratelimit:{scope}:{id}:{bucket}:{window}`, written and read by the API middleware, TTL one window; drop *planned*).

- [ ] **Step 9: Commit** — `feat(shared)!: rate-limit api requests per session and per ip` (body: why, `Refs #52`).

### Task 2: Count new sessions and document 429

**Files:**
- Modify: `api/convertly_api/sessions/dependencies.py`, `api/convertly_api/common/openapi.py`, `api/tests/common/test_ratelimit.py`, `api/tests/test_openapi.py`

**Interfaces:**
- Consumes: Task 1 `hit`, `limit_for`, `client_key`, `keys.ratelimit`, `RateLimitedHttpError`
- Produces: `async def count_new_session(redis: Redis, host: str | None) -> None` in `common/ratelimit.py` (raises `RateLimitedHttpError` when over; no-op when disabled)

- [ ] **Step 1: Failing tests.**

```python
def test_sessions_created_by_writes_are_counted(limited_sessions):  # session limit 2
    for _ in range(2):
        assert fresh_client().get("/api/v1/session").status_code == 200
    r = fresh_client().get("/api/v1/session")
    assert r.status_code == 429 and "convertly_session" not in r.cookies

def test_resumed_session_not_counted(limited_sessions): ...  # same client, 5 x GET /session -> all 200

# test_openapi.py
def test_every_limited_operation_documents_429(): ...  # all ops except health, ready: 429 with headers X-RateLimit-Limit/Remaining/Reset and Retry-After, example code rate_limited
```

- [ ] **Step 2: Run** — expected FAIL.
- [ ] **Step 3:** `session_or_new` calls `count_new_session(redis, request.client.host if request.client else None)` before `create_session`. `POST /sessions` is already counted by the middleware's `session` bucket; it does not call `count_new_session` (it would count twice).
- [ ] **Step 4:** In `openapi.install`'s `_document_errors`, add `429` (example from `RateLimitedHttpError`) with the four response headers to every operation except `health` and `ready`.
- [ ] **Step 5: Run** `uv run pytest api/tests -n auto` — PASS; run `make api-types` from the repo root.
- [ ] **Step 6: Commit** — `feat(shared): count new sessions and document 429` with the regenerated `docs/openapi.json` and `schema.d.ts`.

### Task 3: Storage quota per session

**Files:**
- Modify: `core/convertly_core/infra/keys.py`, `core/convertly_core/infra/lua/take_file_fn.lua`, `take_file.lua`, `release_file.lua`, `core/convertly_core/infra/scripts.py` (`take_file_args`, `release_file_args`), `api/convertly_api/files/lua/create_upload.lua`, `api/convertly_api/files/repository.py`, `api/convertly_api/files/service.py`, `api/convertly_api/files/uploads.py`, `api/convertly_api/common/errors.py`, `core/convertly_core/settings.py`, `.env.example`, `docs/info/redis-keys.md` (§4 or §5: `quota:{owner}`)
- Test: `core/tests/infra/test_scripts.py` (or the existing scripts test module), `api/tests/files/test_quota.py`, worker and scheduler tests that build `take_file_args` / `release_file_args` keep passing

**Interfaces:**
- Produces: `keys.quota(owner: str) -> str`; `take_file_args` and `release_file_args` append `keys.quota(owner)` as the last KEY (callers unchanged); `take_file(...)` Lua function gains a `quota_key` parameter; `StorageQuotaExceededHttpError` (413, `storage_quota_exceeded`, "This session's storage is full; delete files or wait for them to expire."); `async def storage_used(redis: Redis, owner: str) -> int` in `files/repository.py`; `repository.create_upload` raises `StorageQuotaExceededHttpError` when the script returns `-1`
- Consumes: nothing from Tasks 1–2

- [ ] **Step 1: Failing tests.**

```python
# core: scripts
def test_take_adds_size_and_extends_expiry(redis): ...  # quota:{owner} bytes == size; PEXPIRETIME == expires_at
def test_release_subtracts(redis): ...
def test_release_never_below_zero(redis): ...  # release the same file twice (second is a no-op 0) and a manual DECR race: bytes >= 0

# api/tests/files/test_quota.py (settings: session_storage_quota=10, max_upload_size=8)
def test_declared_size_over_quota_is_413_before_body(client): ...  # Content-Length 11 -> 413 storage_quota_exceeded, exploding body
def test_upload_over_quota_after_stream(client): ...  # two 6-byte files: second -> 413, no file:, no blob ref, staged file gone
def test_chunked_upload_over_quota_after_stream(client): ...  # no Content-Length: same 413 after streaming
def test_dedup_hit_passes_at_quota(client): ...  # same 6 bytes twice -> 201/200, bytes still 6
def test_delete_frees_quota(client): ...
def test_result_over_quota_is_stored(redis): ...  # SUCCEED via core script with bytes already at quota: result record exists, bytes > quota
```

- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Lua.** `take_file`: `HINCRBY quota bytes size`, then `PEXPIREAT quota expires_at` plainly when it has no TTL, else with `GT`. `release_file`: read `size` from the file hash before `DEL`; `HINCRBY quota bytes -size`; if the result < 0, `HSET` it to 0. `create_upload.lua`: ARGV[1] = quota in bytes, then the TAKE_FILE arguments shifted by one; after the dedup lookup, if `HGET quota bytes + size > quota` return `-1`.
- [ ] **Step 4: Python.** Pre-check in the upload intake (`receive_checked_upload` gets the owner's current usage passed in, or a new `check_quota(request, used: int)` next to `check_declared_size`): `used + (Content-Length or max_upload_size) > session_storage_quota` → `StorageQuotaExceededHttpError` before reading. The one-shot `POST /conversions` path uses the same intake. On `-1` from the script the staged file is deleted (the existing failure path in `store_upload`). Add `StorageQuotaExceededHttpError` to the `error_responses` of `upload_file` and `create_conversion` (`files/openapi.py`, `conversions/openapi.py`).
- [ ] **Step 5: Run** `uv run pytest -n auto` (whole backend: core, api, worker, scheduler) — PASS.
- [ ] **Step 6:** `redis-keys.md`: `quota:{owner}` row (HASH `bytes`; written by every take and release script; read by the API on upload; expiry = latest file `expires_at`); `files:owner` row: drop "quota *(planned)*".
- [ ] **Step 7: Commit** — `feat(shared): add per-session storage quota` (`Refs #46, #52`), with `make api-types` output.

### Task 4: Active-conversions limit

**Files:**
- Modify: `core/convertly_core/infra/keys.py`, `api/convertly_api/conversions/lua/create_conversion.lua`, `api/convertly_api/conversions/repository.py`, `api/convertly_api/conversions/service.py`, `core/convertly_core/infra/lua/succeed.lua`, `finish.lua`, `cancel.lua`, `core/convertly_core/infra/scripts.py` (`succeed_args`, `finish_args`, `cancel_args` add `keys.convs_active(owner)`), `api/convertly_api/common/errors.py`, settings, `.env.example`, `docs/info/redis-keys.md` §6
- Test: `api/tests/conversions/test_active_limit.py`, core script tests

**Interfaces:**
- Produces: `keys.convs_active(owner: str) -> str`; `ActiveConversionsLimitHttpError` (429, `active_conversions_limit`, "Too many conversions are queued or running; wait for one to finish.", `Retry-After: 5`); `repository.create_conversion` returns `Literal[1, 0, -2]` (created, file gone, over the limit); `async def active_count(redis: Redis, owner: str) -> int`
- Consumes: none

- [ ] **Step 1: Failing tests** (settings `max_active_conversions=2`):

```python
def test_third_active_submit_is_429(client, add_worker): ...  # code active_conversions_limit, Retry-After 5, no conv: created
def test_finishing_frees_a_slot(...): ...  # SUCCEED / FINISH failed / CANCEL queued each -> next submit 202
def test_requeue_keeps_slot(...): ...
def test_stale_member_pruned(redis, client): ...  # SADD a missing id and a succeeded one -> submit passes
def test_reuse_hit_and_idempotent_replay_pass_at_limit(...): ...
```

- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Lua.** `create_conversion.lua` gets `convs:active:{owner}` as a new last KEY and the limit as a new ARGV after the session-event TTL (fields shift by one): `SMEMBERS`, `SREM` each whose `conv:{id}` status is missing or not `not_started`/`in_progress`, then `SCARD >= limit` → return `-2` before pinning; else `SADD` and `PEXPIRE` to the session TTL. `succeed`, `finish`, `cancel` (queued branch only) `SREM` the id. `requeue` unchanged.
- [ ] **Step 4:** `service.create` maps `-2` to `ActiveConversionsLimitHttpError`; the reuse and idempotency paths run before the script, so they never hit it.
- [ ] **Step 5: Run** the whole backend suite — PASS.
- [ ] **Step 6:** `redis-keys.md` §6 row for `convs:active:{owner}` (SET; API create adds, `SUCCEED`/`FINISH`/`CANCEL` remove; TTL session TTL from last create).
- [ ] **Step 7: Commit** — `feat(shared): limit active conversions per session` with `make api-types` output.

### Task 5: Free-space check before an upload

**Files:**
- Modify: `api/convertly_api/files/uploads.py`, `api/convertly_api/common/errors.py`, settings, `.env.example`
- Test: `api/tests/files/test_free_space.py`

**Interfaces:**
- Produces: `StorageFullHttpError(ServiceUnavailableHttpError)` (`storage_full`, "The server is low on disk space; try again later."); `async def check_free_space(storage: Storage, expected: int) -> None` in `files/uploads.py`
- Consumes: `files.service.in_storage`, `Storage.free_space() -> int`

- [ ] **Step 1: Failing tests** (monkeypatch `storage.free_space`):

```python
def test_low_space_is_503_before_body(client, storage, monkeypatch): ...  # free = MIN_FREE_SPACE + 10, Content-Length 11 -> 503 storage_full, Retry-After 5, exploding body
def test_enough_space_passes(...): ...
def test_chunked_upload_uses_max_size(...): ...  # no Content-Length: expected = max_upload_size
def test_one_shot_conversion_checked_too(...): ...
```

- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3:** `check_free_space` runs `storage.free_space` through `in_storage` and raises when `free - expected < settings.min_free_space`, logging at `warning` with the free bytes. Called in the intake right after the size and quota checks. Add `StorageFullHttpError` to the `error_responses` of `upload_file` and `create_conversion`.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** — `feat(shared): refuse uploads when the disk is low` (`Refs #46`), with `make api-types` output.

### Task 6: Share links

**Files:**
- Create: `api/convertly_api/shares/__init__.py`, `router.py`, `service.py`, `schemas.py`, `tokens.py`
- Modify: `api/convertly_api/router.py` (include the shares router), `api/convertly_api/files/service.py` and `files/router.py` (extract the response building), `api/convertly_api/common/errors.py`, settings, `.env.example`
- Test: `api/tests/shares/test_shares.py`, `api/tests/shares/test_tokens.py`

**Interfaces:**
- Produces:
  - `tokens.make(conv_id: str, expires_at_ms: int) -> str`, `tokens.read(token: str, *, now_ms: int) -> str | None` (conv id, or None for bad signature, malformed or expired); key = `HMAC-SHA256(SESSION_SECRET, b"share-link")`
  - `POST /v1/conversions/{conversion_id}/share`, function `share_conversion`, body `ShareIn {ttl_seconds: int = SHARE_LINK_TTL_SECONDS, 60..86400}` (optional body), `201` `ShareOut {url: str, expires_at: datetime}`; errors 400, 401, 403, 404, 409 `result_not_ready`, 429
  - `GET /v1/shared/{token}`, function `download_shared`, no session dependency; errors 404, 416, 429
  - `ResultNotReadyHttpError` (409, `result_not_ready`, "The conversion has no result yet.")
  - `def file_response(found: Download, *, if_none_match: str | None, extra: Mapping[str, str]) -> Response` in `files/router.py` or a `files/responses.py` (both download routes call it)
- Consumes: `conversions.service` owned lookup (`404` for another session), `files.repository.get_file` by id without owner check for the shared route, `files.service.download`

- [ ] **Step 1: Failing tests.**

```python
def test_share_and_download(client, succeeded_conversion): ...  # 201, url starts /api/v1/shared/, anonymous client gets 200 + same bytes, ETag, Referrer-Policy no-referrer, Cache-Control "private, no-store", no Set-Cookie
def test_shared_304_and_range(...): ...
def test_ttl_capped_by_result_expiry(...): ...  # ttl 86400, result expires in 100 s -> expires_at == result expires_at
def test_expired_link_404(...): ...  # monkeypatch now
def test_tampered_token_404(...): ...
def test_session_token_is_not_a_share_token(...): ...  # GET /shared/<session cookie value> -> 404
def test_not_succeeded_is_409(...): ...
def test_other_session_is_404(...): ...
def test_shared_after_result_deleted(...): ...  # DELETE result file -> 404
def test_ttl_bounds(...): ...  # 59 and 86401 -> 400 invalid_field
```

- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3:** `tokens.py`: `base64url(f"{conv_id}.{expires_at_ms}")` + `.` + `base64url(hmac)`; compare with `hmac.compare_digest` on bytes. `service.share(redis, session, conversion_id, ttl) -> ShareOut`; `service.open_shared(redis, storage, token) -> Download` returning `404` (`NotFoundHttpError("File")`) for every failure, including a result file whose record is gone or expired.
- [ ] **Step 4:** Routes; the shared route adds `Referrer-Policy: no-referrer` and `Cache-Control: private, no-store`; it is a `GET`, so the middleware counts it in `read` by IP.
- [ ] **Step 5: Run** `uv run pytest api/tests -n auto` — PASS; `make api-types`.
- [ ] **Step 6: Commit** — `feat(shared): add expiring share links for results` (`Refs #52`).

### Task 7: Log hygiene, session usage, limits and privacy page

**Files:**
- Create: `api/convertly_api/common/logfilter.py`, `docs/info/privacy.md`, `api/tests/test_log_hygiene.py`
- Modify: `api/convertly_api/main.py` (install the filter on `uvicorn.access`), `api/convertly_api/system/schemas.py` + `service.py` (`LimitsOut`), `api/convertly_api/sessions/schemas.py` + `router.py` (`SessionOut`), any log call the audit finds, `src/backend/AGENTS.md` (FastAPI section: rate-limit middleware, quotas, shares domain), `docs/info/redis-keys.md` cross-links
- Test: `api/tests/test_sessions.py`, `api/tests/test_foundation.py` (limits)

**Interfaces:**
- Produces: `class MaskSharedTokens(logging.Filter)` replacing the path segment after `/shared/` with `***` in `record.args`; `LimitsOut.session_storage_quota: int`, `LimitsOut.max_active_conversions: int`; `SessionOut.storage_used: int`, `SessionOut.active_conversions: int`
- Consumes: Task 3 `storage_used`, Task 4 `active_count`

- [ ] **Step 1: Failing tests.**

```python
def test_limits_report_quotas(client): ...  # values equal settings
def test_session_reports_usage(client): ...  # after one 6-byte upload: storage_used 6, active_conversions 0
def test_access_log_masks_share_token(caplog): ...  # format a uvicorn access record for GET /api/v1/shared/abc.def -> "/api/v1/shared/***"
def test_no_secrets_or_names_in_logs(client, caplog, succeeded_conversion): ...
    # DEBUG level over upload "secret-name.png" -> convert -> share -> shared download:
    # no log message contains the session credential, the share token, the cookie header value or "secret-name"
```

- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3:** Implement the fields and the filter; fix every log call the capture test flags (log the file id instead of its name).
- [ ] **Step 4:** Write `docs/info/privacy.md` with the header table (`| Status | Updated | Design by |`, `Current`, `2026-12-10`, the designer's GitHub link as in the other pages), covering exactly the points in spec item 6. Check `core/convertly_core/converters/` for which converters strip metadata and name only those.
- [ ] **Step 5: Run** `make check` from the repo root — PASS; `make api-types`.
- [ ] **Step 6: Commit** — `feat(shared): report quotas and usage, mask share tokens in logs` (`Refs #52`).
