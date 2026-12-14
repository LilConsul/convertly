# Abuse protection, infrastructure side: implementation plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-11 | 2026-12-11 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The nginx rate-limit backstop and a non-spoofable client IP, share-token masking in nginx logs, production TLS, and the worker sandbox (non-root, read-only, no egress, resource caps, per-tool limits, whole-conversion and queue timeouts), as items 1 (nginx part), 4, 5 (nginx part) and 7 of the spec describe.

**Architecture:** nginx config splits into a shared API-locations snippet plus one server file per stage (dev: plain HTTP; prod: HTTPS with an HTTP redirect). Compose gets two networks (`edge`, `internal: true`) and per-service hardening. `run_tool` gains a `prlimit` prefix and a private `HOME`/`TMPDIR`; the worker gets a deadline next to its cancel watcher; the scheduler fails conversions that waited too long.

**Tech Stack:** nginx (official alpine image, envsubst templates), Docker Compose, Debian slim Python images, util-linux `prlimit`, Python 3.14 (worker, scheduler, core), pytest.

**Spec:** [`docs/superpowers/specs/2026-12-10-abuse-protection-hardening-design.md`](../specs/2026-12-10-abuse-protection-hardening-design.md)

Companion: [`2026-12-10-abuse-protection-api.md`](2026-12-10-abuse-protection-api.md). Both touch `convertly_core/settings.py` and `.env.example` (different blocks); whichever merges second rebases. Task 2 here masks `/api/v1/shared/` paths, which the API plan adds; the mask works before that route exists.

## Global Constraints

- Every service change goes into both `docker-compose.yml` and `docker-compose.prod.yml` unless the item is prod-only (TLS).
- nginx env defaults: `NGINX_API_RATE=50r/s`, `NGINX_API_BURST=100`, `NGINX_API_CONN=50`; `limit_req_status 429; limit_conn_status 429;`; the 429 body is `{"trace": "<$request_id>", "status_code": 429, "errors": [{"code": "rate_limited", "message": "Too many requests; slow down.", "more_info": "/api/openapi.json#/components/schemas/ErrorCode", "target": null}]}` with `Retry-After: 1` and `X-Request-ID: $request_id`. `more_info` must equal `ERROR_CODE_SCHEMA_URL` in `common/errors.py`; check its value.
- `X-Forwarded-For $remote_addr` (overwrite) in every proxied location.
- UID/GID `10001`, user `convertly`, in the api, worker and scheduler images; `/data` created and owned by it in each.
- Worker hardening: `read_only: true`; `tmpfs: /tmp` sized `${WORKER_TMPFS_SIZE:-1g}` / `${WORKER_SLOW_TMPFS_SIZE:-2g}`; `deploy.resources.limits` `${WORKER_CPUS:-2}`/`${WORKER_MEMORY:-2g}` and `${WORKER_SLOW_CPUS:-4}`/`${WORKER_SLOW_MEMORY:-4g}`; `pids_limit: 512`; `CONVERTLY_TOOL_MEMORY_LIMIT` `1GB` fast, `2GB` slow; `HOME=/tmp/home`; `PYTHONDONTWRITEBYTECODE=1`.
- Networks: `edge` (nginx, api; frontend in dev), `internal` with `internal: true` (api, scheduler, worker, worker-slow, redis).
- New settings: `CONVERSION_TIMEOUT_SECONDS=900` (worker; validated `>= core.tool_timeout_seconds`), `QUEUE_TIMEOUT_SECONDS=86400` (scheduler), core `CONVERTLY_TOOL_MEMORY_LIMIT` (bytes with units like `CONVERTLY_MAX_INPUT_SIZE`, default unset). Grace after the deadline: 30 s (a module constant, not a setting).
- TLS (prod only): `TLS_CERT_FILE`, `TLS_KEY_FILE` required by `docker-compose.prod.yml` (`${VAR:?...}`), mounted read-only at `/etc/nginx/tls/cert.pem` and `/etc/nginx/tls/key.pem`; ACME webroot volume at `/var/www/acme`; TLS 1.2 and 1.3, Mozilla intermediate; `Strict-Transport-Security: max-age=31536000`; `listen 443 ssl; http2 on;`.
- Every new `docs/howto/` page starts with its `#` title and the `| Status | Updated | Design by |` table.
- Job names are required checks: do not rename `[Docker] Build <image>`; adding steps to it is fine.

## Review Focus

- A dev volume created by an earlier root-run stack: the non-root API fails with `PermissionError` on `/data`. The howto must say `docker compose down -v` once; `/ready` reports storage not writable rather than the API crashing. → Task 4 step adds the note and a manual check.
- A tool that legitimately reserves large virtual memory (LibreOffice, JVM-style tools) dies under `RLIMIT_AS`: the failure message must name the memory limit so it is diagnosable. → Task 5 test `test_memory_kill_message_names_limit`.
- Cancel and timeout racing: a user cancel arriving after the deadline fired must finish `failed`/`timeout` exactly once, never both. → Task 6 test `test_cancel_after_deadline_is_timeout`.
- Conversions waiting on a queue with no live worker are the main real case for the queue timeout; failing them must also unpin the source file and free the active slot. → Task 7 test `test_waiting_too_long_fails_and_unpins`.
- A client-sent `X-Forwarded-For: 1.2.3.4` must not reach the API as the client IP. → Task 1 smoke check.

---

### Task 1: nginx config split, client IP and rate-limit backstop

**Files:**
- Create: `src/nginx/api.conf.template` (the `/api/` and events locations, shared), `src/nginx/http.conf.template` (dev server: port 80), `src/nginx/20-rate-limits.envsh`, `src/nginx/smoke.sh`
- Modify: `src/nginx/Dockerfile` (templates per stage; `NGINX_ENVSUBST_FILTER` also passes `NGINX_API_RATE|NGINX_API_BURST|NGINX_API_CONN`), remove `src/nginx/default.conf.template`, `docker-compose.yml` and `docker-compose.prod.yml` (nginx `environment`), `.env.example`

**Interfaces:**
- Produces: `api.conf.template` rendered to `/etc/nginx/snippets/api.conf` and included by each stage's server block (Task 3 includes it in the 443 server); zones `api_req`, `events_req`, `api_conn` in the `http` context (a `conf.d` file, since templates render into `conf.d`); a named location `@rate_limited` returning the JSON body.

- [ ] **Step 1: Write `smoke.sh`** (POSIX sh, runs against a running stack, base URL as `$1`, default `http://localhost`): sends `NGINX_API_BURST + 20` parallel `GET /api/v1/formats` with `curl` and asserts at least one `429` whose body has `"code": "rate_limited"` and a `X-Request-ID` header; asserts `/api/v1/health` with `X-Forwarded-For: 1.2.3.4` still works. The IP assertion is manual (see Step 5).
- [ ] **Step 2: Restructure the config.** `limit_req_zone $binary_remote_addr zone=api_req:10m rate=${NGINX_API_RATE};`, the same for `events_req` (rate `10r/s` fixed: reconnects only), `limit_conn_zone $binary_remote_addr zone=api_conn:10m;`. In `/api/`: `limit_req zone=api_req burst=${NGINX_API_BURST} nodelay; limit_conn api_conn ${NGINX_API_CONN};` plus `error_page 429 = @rate_limited;`. In the events location: `limit_req zone=events_req burst=20 nodelay; limit_conn api_conn ${NGINX_API_CONN};`. A separate exact `location = /api/v1/health` without limits. Every proxied location sets `proxy_set_header X-Forwarded-For $remote_addr;` (the server-level `$proxy_add_x_forwarded_for` goes).
- [ ] **Step 3: `20-rate-limits.envsh`** validates the three variables (rate matches `^[0-9]+r/[sm]$`, the others whole numbers) and exports defaults, exiting 1 with a clear message otherwise, like `10-client-max-body-size.envsh`.
- [ ] **Step 4: Build and run** `make up`, then `sh src/nginx/smoke.sh` — expected: `429` seen, JSON body, health fine. `docker compose exec nginx nginx -t` — `syntax is ok`.
- [ ] **Step 5: Manual IP check:** `curl -H 'X-Forwarded-For: 1.2.3.4' http://localhost/api/v1/health` and confirm in `make logs` (uvicorn access line) that the client is the docker gateway, not `1.2.3.4`. Note the result in the commit body.
- [ ] **Step 6: Commit** — `feat(shared): add nginx rate-limit backstop and trust only the edge ip` (`Refs #52`).

### Task 2: Mask share tokens in the nginx access log

**Files:**
- Modify: `src/nginx/api.conf.template` or a new `src/nginx/log.conf` in `conf.d`, `src/nginx/smoke.sh`

**Interfaces:**
- Produces: `map $request_uri $masked_uri` turning `~^(/api/v1/shared/)[^/?]+(.*)$` into `$1***$2`; `log_format masked` = the `main` format with `$masked_uri` in place of `$request`'s URI; `access_log /var/log/nginx/access.log masked;` at server level.

- [ ] **Step 1:** Extend `smoke.sh`: request `/api/v1/shared/abc.def`, then `docker compose logs nginx` must contain `/api/v1/shared/***` and not `abc.def`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3:** Add the map and the format (`'$remote_addr - [$time_local] "$request_method $masked_uri $server_protocol" $status $body_bytes_sent "$http_referer" "$http_user_agent" $request_id'`).
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** — `feat(shared): mask share tokens in nginx access logs`.

### Task 3: TLS in production

**Files:**
- Create: `src/nginx/https.conf.template` (prod: 80 → ACME + 301, 443 with TLS, includes `snippets/api.conf` and `snippets/frontend.conf`), `docs/howto/deploy-tls.md`
- Modify: `src/nginx/Dockerfile` (prod stage uses `https.conf.template`, `EXPOSE 443`, healthcheck stays on the HTTP `/nginx-health`, which the 80 server keeps serving), `docker-compose.prod.yml` (ports `80:80`, `443:443`; TLS env with `:?`; read-only bind mounts of the two files; `acme-webroot` volume), `.env.example` (TLS block), `AGENTS.md` (nginx line: prod serves HTTPS), `Makefile` `up-prod` info line (https://localhost/)

- [ ] **Step 1:** Write `https.conf.template` with the constraints in Global Constraints; `ssl_session_cache shared:SSL:10m`, `ssl_session_timeout 1d`, `ssl_session_tickets off`, `add_header Strict-Transport-Security "max-age=31536000" always;`.
- [ ] **Step 2:** Generate a self-signed pair into a temp dir (`openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost`), set `TLS_CERT_FILE`/`TLS_KEY_FILE` to it, `make up-prod`.
- [ ] **Step 3: Verify:** `curl -kI https://localhost/` → `200`, `strict-transport-security` present, `curl -kI --http2 https://localhost/api/v1/health` → `HTTP/2 200`; `curl -I http://localhost/x` → `301` to `https://localhost/x`; `curl http://localhost/.well-known/acme-challenge/none` → `404` from the webroot (not a redirect); in a browser at `https://localhost/` the session cookie is set with `Secure` and an upload then `GET /files` finds it. `docker compose -f docker-compose.prod.yml up` without the TLS vars fails with the `:?` message.
- [ ] **Step 4:** Write `docs/howto/deploy-tls.md` (`Status: Current`, `Updated: 2026-12-10`): certbot `certonly --webroot -w <acme volume path>` for a domain, setting the two vars, renewal by cron with `docker compose -f docker-compose.prod.yml exec nginx nginx -s reload`, the self-signed recipe from Step 2, and behind another TLS proxy: drop the 443 server and set `X-Forwarded-For` from the proxy's header with `set_real_ip_from`.
- [ ] **Step 5: Commit** — `feat: serve production over https with http/2` (`Refs #52, #50`).

### Task 4: Non-root images, networks and worker container hardening

**Files:**
- Modify: `src/backend/api/Dockerfile`, `src/backend/worker/Dockerfile`, `src/backend/scheduler/Dockerfile`, `docker-compose.yml`, `docker-compose.prod.yml`, `.env.example`, `docs/howto/deploy-tls.md` (volume note) or `README`-level note in `AGENTS.md` "Working rules"

**Interfaces:**
- Produces: the user, `/data` ownership, networks and limits in Global Constraints. Task 8's check relies on all of them.

- [ ] **Step 1:** In each image, before `COPY`: `RUN groupadd --gid 10001 convertly && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin convertly && mkdir -p /data && chown 10001:10001 /data`; at the end `USER 10001:10001`. Worker image also `ENV HOME=/tmp/home PYTHONDONTWRITEBYTECODE=1`. Confirm `prlimit` exists in the worker image (`docker run --rm <img> prlimit --version`); install `util-linux` only if it does not.
- [ ] **Step 2:** Compose (both files): the `edge` and `internal` networks; each service's `networks:`; on `worker` and `worker-slow`: `read_only`, `tmpfs`, `deploy.resources.limits`, `pids_limit`, `CONVERTLY_TOOL_MEMORY_LIMIT`. The dev stack's Compose Watch `sync` into a read-only worker: if `sync+restart` cannot write `/app`, switch the worker's watch to `rebuild` and say so in the compose comment.
- [ ] **Step 3: Verify:** `docker compose down -v && make up`; upload and convert a PNG in the browser end to end; `docker compose exec worker id -u` → `10001`; `docker compose exec worker sh -c 'touch /app/x'` → `Read-only file system`; `docker compose exec worker python -c "import socket; socket.create_connection(('1.1.1.1', 443), 3)"` → error; `docker compose exec api python -c "import socket; socket.create_connection(('1.1.1.1', 443), 3)"` → connects (API keeps egress via `edge`). Same for `make up-prod`.
- [ ] **Step 4:** Note in the howto and `.env.example` that a volume created by an older root stack needs `docker compose down -v` once.
- [ ] **Step 5: Commit** — `build: run services as non-root and sandbox the worker containers` (`Refs #49`).

### Task 5: `run_tool`: per-tool limits and a private home

**Files:**
- Modify: `src/backend/core/convertly_core/framework/process.py`, `src/backend/core/convertly_core/core_settings.py`, `.env.example` (engine block), `docs/howto/extend-core.md` (one line: tools get a private `HOME`, and a memory limit in the worker)
- Test: `src/backend/core/tests/framework/test_process.py`

**Interfaces:**
- Produces: `CoreSettings.tool_memory_limit: ByteSize | None = None` (same unit parsing as `max_input_size`); `def limited_argv(argv: list[str], *, memory: int | None, cpu_seconds: float, platform: str = sys.platform) -> list[str]` (returns `["prlimit", f"--as={memory}", f"--cpu={ceil(cpu_seconds)}", "--", *argv]` on Linux when `memory` is set, else `argv`); `run_tool` signature unchanged.
- Consumes: none

- [ ] **Step 1: Failing tests.**

```python
def test_limited_argv_linux():
    assert limited_argv(["ffmpeg", "-i", "a"], memory=1_000_000_000, cpu_seconds=299.5, platform="linux") == [
        "prlimit", "--as=1000000000", "--cpu=300", "--", "ffmpeg", "-i", "a"]

@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_limited_argv_elsewhere(platform):
    assert limited_argv(["x"], memory=1, cpu_seconds=1, platform=platform) == ["x"]

def test_no_memory_limit_no_prefix():
    assert limited_argv(["x"], memory=None, cpu_seconds=1, platform="linux") == ["x"]

def test_tool_gets_private_home_and_tmp(tmp_path): ...  # run_tool of `python -c "import os; print(os.environ['HOME'], os.environ['TMPDIR'])"`: both under a fresh dir, removed after the call; on win32 TMP/TEMP instead

@pytest.mark.skipif(sys.platform != "linux", reason="prlimit")
def test_memory_kill_message_names_limit(use_core_settings): ...  # tool_memory_limit=200MB; tool allocates 1 GB -> ConversionFailedError whose message contains "memory limit" and "200"

def test_missing_tool_still_reported_with_prefix(...): ...  # memory set, program absent: MissingToolError naming the program, not prlimit (check the program with shutil.which before prefixing)
```

- [ ] **Step 2: Run** `uv run pytest core/tests/framework/test_process.py` — FAIL.
- [ ] **Step 3:** Implement: resolve the program with `shutil.which` first (`MissingToolError` as today); build the argv with `limited_argv`; create `home = Path(tempfile.mkdtemp(prefix="tool-", dir=cwd or None))`, pass `env={**os.environ, "HOME": home, "TMPDIR": home}` (Windows: `TMP`, `TEMP`), remove it in a `finally`. On a non-zero exit with a memory limit set: a death by signal (`returncode < 0`) or stderr containing `memory` (case-insensitive) → `ConversionFailedError(f"{name} ran out of memory (memory limit {limit} bytes)")`; `SIGXCPU` → `ToolTimeoutError`.
- [ ] **Step 4: Run** the core suite — PASS (`uv run pytest core -n auto`).
- [ ] **Step 5: Commit** — `feat(be): limit tool memory and give each tool a private home` (`Refs #49`).

### Task 6: Whole-conversion timeout in the worker

**Files:**
- Modify: `src/backend/worker/convertly_worker/tasks.py`, `src/backend/core/convertly_core/settings.py` (`conversion_timeout_seconds` and its validator), `.env.example`
- Test: `src/backend/worker/tests/test_tasks.py` (or the module that tests `_run_cancellable`)

**Interfaces:**
- Produces: `Settings.conversion_timeout_seconds: float = Field(default=900, gt=0)`, validator `conversion_timeout_seconds >= core.tool_timeout_seconds`; `_DEADLINE_GRACE_SECONDS: Final = 30` in `tasks.py`; `class ConversionDeadlineError(ConvertlyError)` is **not** added: a timed-out conversion is finished with `StoredError(code="timeout", message=f"The conversion took longer than {n} seconds.")`.
- Consumes: Task 5 nothing; existing `_run_cancellable`, `_finish`, `ConversionCancelledError`.

- [ ] **Step 1: Failing tests** (settings `conversion_timeout_seconds=0.2`, `cancel_poll_seconds=0.05`, a fake `run_job` that loops until `cancelled()` then raises `ConversionCancelledError`, and one that ignores `cancelled` and sleeps):

```python
async def test_deadline_fails_with_timeout(...): ...  # conv:{id} status failed, errors[0].code == "timeout", not cancelled
async def test_cancel_before_deadline_is_cancelled(...): ...
async def test_cancel_after_deadline_is_timeout(...): ...  # cancel flag set after the deadline fired -> failed/timeout, one FINISH only
async def test_stuck_thread_finished_after_grace(..., monkeypatch): ...  # grace patched to 0.1: run_job never returns -> failed/timeout, task returns, error logged
def test_timeout_shorter_than_tool_timeout_rejected(): ...  # Settings(_env_file=None, conversion_timeout_seconds=10) with tool timeout 300 -> ValidationError
```

- [ ] **Step 2: Run** `uv run pytest worker -n 0 -k deadline` — FAIL.
- [ ] **Step 3:** In `_run_cancellable`: a second task sleeps `conversion_timeout_seconds`, then sets a `timed_out` flag and `cancelled`. The thread future is awaited with `asyncio.wait_for(..., timeout=...)` only after the deadline fired (grace); on grace expiry log at `error` and stop waiting. `_convert` catches `ConversionCancelledError` (and the grace path): if `timed_out` is set, finish `FAILED` with the timeout error, else `CANCELLED` as today. The poller and the deadline task are both cancelled in the `finally`.
- [ ] **Step 4: Run** the worker suite — PASS.
- [ ] **Step 5: Commit** — `feat(be): fail conversions that run past the conversion timeout` (`Refs #49`).

### Task 7: Queue timeout in the scheduler

**Files:**
- Create: `src/backend/scheduler/convertly_scheduler/queue_timeout.py`
- Modify: `src/backend/scheduler/convertly_scheduler/main.py` (`cleanup_job` calls it first), `src/backend/scheduler/convertly_scheduler/dispatcher.py` (make `_fail` public as `fail_waiting`, or import it; one function, used by both), `src/backend/core/convertly_core/settings.py` (`queue_timeout_seconds`), `.env.example`, `docs/info/redis-keys.md` §6 (stuck conversions no longer wait forever)
- Test: `src/backend/scheduler/tests/test_queue_timeout.py`

**Interfaces:**
- Produces: `async def fail_waiting_too_long(redis: Redis, *, now: int) -> int` (count failed); walks `pending:{queue}:sessions` and each owner's `pending:{queue}:{owner}` for both queues, loads each `conv:{id}`, and for `not_started` ones with `created_at <= now - queue_timeout_seconds * 1000` calls the dispatcher's fail with `StoredError(code="timeout", message="The conversion waited too long in the queue.")`.
- Consumes: `dispatcher._fail` (renamed `fail_waiting(redis, conv, error)`), `keys.pending`, `keys.pending_sessions`.

- [ ] **Step 1: Failing tests:**

```python
async def test_waiting_too_long_fails_and_unpins(redis): ...  # created 25 h ago, no workers: failed/timeout, file:{id}:pins empty, off pending list, convs:active member gone if the key exists
async def test_recent_waiting_kept(redis): ...
async def test_running_not_touched(redis): ...  # in_progress older than the timeout stays
async def test_both_queues_walked(redis): ...
```

- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3:** Implement; read the lists with `LRANGE` in chunks of 500; `fail_waiting` emits the terminal event as `_fail` does today.
- [ ] **Step 4: Run** the scheduler suite — PASS.
- [ ] **Step 5: Commit** — `feat(be): fail conversions that wait too long in the queue` (`Refs #48`).

### Task 8: Sandbox check script, make target and CI

**Files:**
- Create: `src/backend/worker/sandbox_check.py`
- Modify: `Makefile` (`sandbox-check` target, `help` line), `.github/workflows/ci.yml` (`[Docker] Build ${{ matrix.image }}`: for `worker`, `load: true` and a step that runs the check), `AGENTS.md` (Commands table: `make sandbox-check`), `src/backend/AGENTS.md` (worker: runs as 10001, read-only root, no egress, `run_tool` limits)

**Interfaces:**
- Consumes: Tasks 4–5 (user, read-only root, `prlimit`, `run_tool`).
- Produces: `python /app/worker/sandbox_check.py` exits 0 and prints one `ok <check>` line per check, or exits 1 naming the first failed check.

- [ ] **Step 1: Write the script** (standard library plus `convertly_core.framework.run_tool`), checks in order: `os.getuid() == 10001`; writing `/app/probe` raises `OSError` (read-only); `/tmp` and `/data/work` writable (create and remove a file); `socket.create_connection(("1.1.1.1", 443), timeout=3)` raises `OSError`; `run_tool([sys.executable, "-c", "bytearray(4 * 1024**3)"])` raises `ConversionFailedError` whose message contains `memory limit`; `run_tool(["sleep", "5"], timeout=1)` raises `ToolTimeoutError`.
- [ ] **Step 2: Make target:** `sandbox-check: check-docker` running `TLS_CERT_FILE=/dev/null TLS_KEY_FILE=/dev/null SESSION_SECRET=sandbox-check-not-a-secret-000000000000 docker compose -f docker-compose.prod.yml run --rm --no-deps --build worker python /app/worker/sandbox_check.py`.
- [ ] **Step 3: Run** `make sandbox-check` — expected: six `ok` lines, exit 0.
- [ ] **Step 4: CI:** in the docker job, for `matrix.image == 'worker'`: `load: true` and `tags: convertly-worker:ci` on the build step, then a step `docker run --rm --read-only --tmpfs /tmp --network none --memory 2g --pids-limit 512 -e CONVERTLY_TOOL_MEMORY_LIMIT=1GB -v sandbox-data:/data convertly-worker:ci python /app/worker/sandbox_check.py`. (`--network none` stands in for the internal network: same check, no egress.)
- [ ] **Step 5: Run** `make check` — PASS (the script is under ruff and ty like the rest).
- [ ] **Step 6: Commit** — `ci: check the worker sandbox in the worker image build` (`Refs #49, #53`).
