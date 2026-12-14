# Phase 2: Reliability Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-07 | 2026-12-07 | [Denys Shevchenko](https://github.com/LilConsul) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Every subagent that writes code loads `superpowers:test-driven-development` first. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Jobs survive dead workers, Redis restarts and a second scheduler; one session cannot
starve the others; conversions can be cancelled, retried safely and reused; expired files leave
the disk.

**Architecture:** The API no longer queues into taskiq. It appends the conversion to a pending
list per session (one Lua script with the record and the pin). A new `scheduler` process holds
`scheduler:lock` and moves jobs round-robin into the taskiq streams, only into free worker
slots. It also requeues the jobs of dead workers and runs the cleanup. Every multi-key change
is a Lua script in `convertly_core.infra.scripts`, shared by the API, the worker and the
scheduler. A conversion's `attempts` counter makes every delivery safe to repeat.

**Tech Stack:** Python 3.14, uv workspace, FastAPI, taskiq + taskiq-redis
(`RedisStreamBroker`), redis-py asyncio, Lua, fakeredis[lua] and taskiq `InMemoryBroker` in
tests.

**Spec:** [`2026-12-05-api-worker-epic.md`](2026-12-05-api-worker-epic.md) Phase 2. Requirements:
issues #46 (Lifetime), #47 (Reliability of submission, Queue), #48 (leases, retries,
cancellation, shutdown, scheduler). Keys: [`docs/info/redis-keys.md`](../../info/redis-keys.md).

## Global Constraints

- `uv run ...` only, never bare `python` or `pip`. Run backend commands from `src/backend`.
- Settings: import the singleton (`from convertly_core.settings import settings`), never
  `Depends(get_settings)`. Every new setting goes into `Settings` **and** `.env.example`.
- Core never imports redis, taskiq or fastapi. Lua scripts in core are plain `str` constants.
- Every key comes from `convertly_core.infra.keys`; every key a script touches is passed in
  `KEYS`. A changed or new key updates `docs/info/redis-keys.md` in the same task.
- Times are epoch milliseconds (`now_ms()`); hash fields are encoded by `infra.records`.
- `status` never leaves a finished status (`succeeded`, `failed`, `cancelled`). A retry moves
  `in_progress` back to `not_started`; nothing else moves backwards.
- Adding an `ErrorCode` is a breaking API change: only the two this plan names.
- Tests: plain `test_*` functions, fakeredis (`FakeAsyncRedis`, Lua on), no real Redis.
- `make check` passes at the end of every task; after `api/` or `core/` changes run
  `make api-types` and stage `docs/openapi.json` and `schema.d.ts`.
- One commit per task, Conventional Commits, `Refs #46` / `#47` / `#48` as relevant.

## Decisions this plan makes

| Question | Decision |
|---|---|
| Lease | A conversion is leased while `status = in_progress` and `worker:{conv.worker}` exists. The heartbeat is the lease renewal. |
| Duplicate deliveries | `Job.attempt` (int, default 1). The start script runs a job only when `conv.attempts == job.attempt - 1`, so a redelivered or re-dispatched copy of a running or finished attempt is skipped and acked. taskiq's own `XAUTOCLAIM` stays on and only ever helps a job whose worker died before starting it. |
| Who requeues | The scheduler: a conversion in `convs:running` whose worker key is gone goes back to the **front** of its session's pending list with `attempts` kept, or fails once `attempts >= JOB_MAX_ATTEMPTS`. |
| Crash retries | A non-`ConvertlyError` crash in the worker uses the same requeue script. A `ConvertlyError` fails at once. |
| Free slots | Per queue: sum of `concurrency` of live `worker:{id}` with that queue, minus `pending + lag` of the stream's `workers` group (`XINFO GROUPS`). A missing group or `lag = nil` counts as 0 / `XLEN`. |
| Dispatch safety | Peek, kick, then advance. A scheduler that dies between kick and advance kicks the same attempt again; the attempt check skips the copy. |
| Cancel | `DELETE /v1/conversions/{id}`: a queued conversion is cancelled at once (`200`); a running one gets `cancel = 1` (`202`) and the worker stops it; a finished one is returned unchanged (`200`). |
| Cancel inside core | `framework/cancel.py`: a context-local check that `run_tool` polls while the tool runs and `report_progress` calls between steps; it raises `ConversionCancelledError` (code `cancelled`). |
| `conv:{id}` lifetime | `PEXPIREAT expires_at` when it reaches a final status. `convs:owner:{owner}` gets `PEXPIREAT ... GT` on every create and drops scores older than `FILE_TTL_SECONDS` then. Conversions own no bytes, so a key TTL is safe here (unlike files). |
| Slow queue | `Converter.queue: ClassVar[Literal["fast", "slow"]] = "fast"`; inputs of `SLOW_QUEUE_MIN_SIZE` bytes or more go to `slow`. One worker process serves one queue (`WORKER_QUEUE`). |
| Job schema | `attempt` is added without bumping `schema_version`: nothing from Phase 1 runs in production. |
| Out of this plan | Local dev without Redis (needs an api↔worker import the layering forbids: decide first); secrets (`secret:{conv_id}`) come with the first converter that has a password (#26); queue `estimated_start` (Phase 3, with metrics). |

## New settings

| Name | Default | Meaning |
|---|---|---|
| `JOB_MAX_ATTEMPTS` | `3` | Starts per conversion before a crash or a lost worker fails it |
| `SCHEDULER_TICK_SECONDS` | `1` | Dispatch interval; the lock is renewed every tick |
| `SCHEDULER_LOCK_SECONDS` | `15` | TTL of `scheduler:lock` |
| `CLEANUP_INTERVAL_SECONDS` | `60` | Expiry sweep, stale pins, orphan blobs, lost jobs |
| `RECONCILE_INTERVAL_SECONDS` | `3600` | Disk against Redis |
| `BLOB_GRACE_SECONDS` | `300` | Orphan blob (and unknown disk file) age before deletion |
| `SLOW_QUEUE_MIN_SIZE` | `50000000` | Input bytes from which a job goes to `slow` |
| `WORKER_QUEUE` | `fast` | Queue this worker serves (`fast` or `slow`) |
| `WORKER_SHUTDOWN_SECONDS` | `300` | How long SIGTERM waits for running jobs |
| `CANCEL_POLL_SECONDS` | `1` | How often a running job checks its cancel flag |
| `IDEMPOTENCY_TTL_SECONDS` | `86400` | Lifetime of `idem:{owner}:{key}` |

## Review Focus

1. A worker killed right after it started a job: exactly one more run, `attempts` goes up by
   one, never two runs at once. (Task 6 test `test_lost_job_is_requeued_once`.)
2. A scheduler killed between kicking a job and advancing its list: the job runs once. (Task 5
   test `test_kick_without_advance_runs_the_job_once`.)
3. A cancel that arrives while an external tool runs: the process tree dies within
   `CANCEL_POLL_SECONDS`, status `cancelled`, work dir gone. (Task 7 tests in core and worker.)
4. A source file that expires while its conversion is still queued: kept, then deleted on the
   first sweep after the conversion ends. (Task 11 test `test_pinned_expired_file_waits_for_its_conversion`.)
5. A second scheduler, or a scheduler whose lock renewal fails mid-tick: no job dispatched
   twice, no cleanup run twice. (Task 4 test `test_lost_lock_stops_the_loop`.)

---

### Task 1: Shared file-reference scripts

**Files:**
- Create: `core/convertly_core/infra/scripts.py`
- Modify: `api/convertly_api/files/repository.py` (drop `_CREATE_UPLOAD`, `_DELETE_FILE`),
  `worker/convertly_worker/tasks.py` (drop the file half of `_SUCCEED`)
- Test: `core/tests/infra/test_scripts.py` (fakeredis is a workspace dev dependency)

**Interfaces:**
- Produces, in `convertly_core.infra.scripts` (Lua source strings plus pure helpers that build
  `KEYS`/`ARGV`, so no Redis import):
  - `TAKE_FILE: Final[str]`, `take_file_args(record: FileRecord) -> tuple[list[str], list[str]]`
    → `(keys, argv)`. Creates `file:{id}`, adds to `files:owner:{owner}` and `files:expiry`,
    `blob:{sha}.refs + 1` (`HSETNX size, created_at`), `ZREM blobs:orphan sha`. Does **not**
    touch `files:hash` (that is upload dedupe, kept in the API's own script).
  - `RELEASE_FILE: Final[str]`, `release_file_args(file_id: str, *, owner: str | None, sha256: str, now: int) -> tuple[list[str], list[str]]`.
    Returns `1` released, `0` gone or not `owner`'s (`owner=None` skips the owner check, for
    the scheduler), `-1` pinned. Deletes `file:{id}`, its `files:owner` / `files:expiry`
    entries and `files:hash:{owner}:{sha}` when it points to this id; `refs - 1`; at `<= 0`
    `ZADD blobs:orphan now sha`.
- The API upload script becomes: `files:hash` check, then the `TAKE_FILE` body. Keep it one
  script by concatenating: `UPLOAD = DEDUPE_PREFIX + TAKE_FILE` is fine, or call `TAKE_FILE`'s
  body as a Lua function defined in the shared string. One `EVAL` per upload either way.

- [ ] **Step 1: Write the failing tests** in `test_scripts.py`:
  `test_take_file_indexes_and_counts_the_blob` (refs `"1"`, `files:owner` and `files:expiry`
  scores, blob not in `blobs:orphan`), `test_take_file_rescues_an_orphan_blob`,
  `test_release_file_marks_the_last_reference_orphan` (refs `"0"`, `blobs:orphan` score = now),
  `test_release_file_keeps_a_shared_blob` (two records, one released → refs `"1"`, not orphan),
  `test_release_file_refuses_while_pinned` (returns `-1`, nothing deleted),
  `test_release_file_checks_the_owner` (`0` for another owner; `owner=None` releases).
- [ ] **Step 2: Run** `uv run pytest -n 0 --no-cov core/tests/infra/test_scripts.py` → FAIL
  (`ModuleNotFoundError: convertly_core.infra.scripts`).
- [ ] **Step 3: Implement** `scripts.py`; switch the API upload/delete and the worker success
  path to it. Behaviour of the existing API and worker tests must not change.
- [ ] **Step 4: Run** `uv run pytest -n 0 --no-cov core/tests/infra api/tests worker/tests` → PASS.
- [ ] **Step 5:** Add `infra/scripts.py` to the `core` row of `src/backend/AGENTS.md` ("Lua
  scripts shared by the services") and to the rule "Change several keys at once in a Lua
  script": "shared scripts live in `convertly_core.infra.scripts`".
- [ ] **Step 6:** `make check`, then commit `refactor(be): share file reference lua scripts`.

### Task 2: Conversion state scripts with attempts and leases

**Files:**
- Modify: `core/convertly_core/infra/scripts.py`, `core/convertly_core/infra/records.py`,
  `core/convertly_core/infra/keys.py`, `core/convertly_core/engine/jobs.py`,
  `worker/convertly_worker/tasks.py`, `api/convertly_api/conversions/schemas.py`,
  `docs/info/redis-keys.md`
- Test: `core/tests/infra/test_scripts.py`, `core/tests/engine/test_jobs.py`,
  `worker/tests/test_tasks.py`, `api/tests/test_conversions.py`

**Interfaces:**
- `keys.CONVS_RUNNING: Final = "convs:running"` (ZSET, member conv id, score `started_at`);
  `keys.pending(queue: str, owner: str) -> str` (`pending:{queue}:{owner}`),
  `keys.pending_sessions(queue: str) -> str` (`pending:{queue}:sessions`).
- `ConversionRecord` gains `attempts: int = 0`, `worker: str | None = None`,
  `cancel: bool = False`, `reuse_key: str | None = None`, `queue_position: int | None = None`.
- `Job` gains `attempt: int = Field(default=1, ge=1)`.
- In `scripts`, each with an `*_args(...)` builder returning `(keys, argv)`:
  - `START` — `start_args(conv_id: str, *, attempt: int, worker: str, now: int)`: returns `1`
    and sets `status in_progress`, `attempts = attempt`, `worker`, `started_at`, `stage start`,
    `percent 0`, `ZADD convs:running now id` only when status is `not_started` or
    `in_progress`, `cancel` is not set and `attempts == attempt - 1`; returns `0` otherwise;
    returns `-1` (and does nothing) when `cancel` is set and status is not final, so the caller
    cancels it.
  - `SUCCEED` — `succeed_args(conv: ConversionRecord, result: FileRecord, *, worker: str, now: int)`:
    `TAKE_FILE` for the result, then status `succeeded`, `result_file`, `finished_at`,
    `stage done`, `percent 100`; `SREM` the source pin; `ZREM convs:running`;
    `PEXPIREAT conv:{id} expires_at`; if `reuse_key` is set,
    `SET reuse:{owner}:{reuse_key} id PXAT expires_at`. Only when `status = in_progress` and
    `worker` matches; `0` otherwise (result not stored).
  - `FINISH` — `finish_args(conv: ConversionRecord, status: ConversionStatus, *, worker: str | None, errors: list[StoredError], now: int)`
    for `failed` and `cancelled`: same guard (`worker=None` skips the worker match, for the
    API and scheduler), unpin, `ZREM convs:running`, `LREM` from its pending list,
    `PEXPIREAT`.
  - `REQUEUE` — `requeue_args(conv: ConversionRecord, *, worker: str | None)`: guard
    `status = in_progress` and worker match; status `not_started`, `HDEL worker`,
    `ZREM convs:running`, `LPUSH pending:{queue}:{owner} id`, and `RPUSH` the owner to
    `pending:{queue}:sessions` unless `LPOS` finds it. Returns `1` / `0`.
- `ConversionOut` gains `attempts: int` (the retry count the issue asks for).
- Worker: `tasks.process(payload, *, redis, storage, worker_id: str)`; a crash (non-
  `ConvertlyError`) calls `REQUEUE` while `conv.attempts < settings.job_max_attempts`, else
  `FINISH failed` with `UNEXPECTED`.

- [ ] **Step 1: Write failing core tests:** `test_start_takes_the_next_attempt_only`
  (attempt 1 on a fresh conv → 1; the same attempt again → 0; attempt 3 when attempts is 1 →
  0), `test_start_refuses_a_cancelled_conversion` (→ -1, status unchanged),
  `test_succeed_needs_the_running_worker` (other worker → 0, no `file:*` created),
  `test_finish_sets_a_ttl_and_unpins` (`PTTL conv:{id}` > 0, pins empty, not in
  `convs:running`), `test_requeue_puts_the_job_first_in_its_session`
  (`LRANGE pending:fast:o` starts with the id, `pending:fast:sessions` holds the owner once,
  status `not_started`, `attempts` unchanged), `test_job_attempt_defaults_to_one`.
- [ ] **Step 2: Write failing worker tests:** `test_a_redelivered_running_job_is_skipped`
  (seed `in_progress`, `attempts=1`, job `attempt=1` → no second result, status unchanged;
  replaces `test_a_redelivered_running_job_runs_again`),
  `test_a_crash_is_retried_while_attempts_remain` (status `not_started`, id at the head of the
  pending list), `test_the_last_crash_fails_the_conversion` (`attempts == JOB_MAX_ATTEMPTS`
  → `failed`, `conversion_failed`), `test_a_conversion_error_is_never_retried`.
- [ ] **Step 3: Run** them → FAIL.
- [ ] **Step 4: Implement**; add `JOB_MAX_ATTEMPTS` to `Settings` and `.env.example`.
- [ ] **Step 5: Run** `uv run pytest -n 0 --no-cov core/tests worker/tests api/tests` → PASS.
- [ ] **Step 6:** `redis-keys.md`: add `convs:running` (§6), the new `conv:{id}` fields, the
  `status` rule (retry moves `in_progress` → `not_started`), lifetime of `conv:{id}`
  ("`PEXPIREAT expires_at` once finished"). `make api-types`, `make check`, commit
  `feat(be): add attempts, leases and retries to conversions`.

### Task 3: Submit into per-session pending lists

**Files:**
- Modify: `api/convertly_api/conversions/{repository,service,router}.py`,
  `api/convertly_api/common/dependencies.py` (drop `BrokerDep` if nothing else uses it),
  `api/convertly_api/main.py` (no broker in the lifespan), `api/tests/conftest.py`,
  `api/tests/test_conversions.py`, `integration_tests/test_end_to_end.py`

**Interfaces:**
- Consumes: `keys.pending`, `keys.pending_sessions` (Task 2).
- `repository.create_conversion(redis, record, *, now: int) -> bool` now also `RPUSH`es the id
  to `pending:{queue}:{owner}`, adds the owner to `pending:{queue}:sessions` when `LPOS` does
  not find it, sets `PEXPIREAT convs:owner:{owner} expires_at GT` and
  `ZREMRANGEBYSCORE convs:owner:{owner} -inf (now - file_ttl_ms)`. Still one script.
- `service.submit(redis, storage, body, *, owner) -> ConversionRecord`: no broker; the work dir
  is no longer created here (the worker creates it).

- [ ] **Step 1: Failing tests:** `test_submit_appends_to_the_session_pending_list`,
  `test_a_session_is_in_the_rotation_once` (two submits → owner once in
  `pending:fast:sessions`), `test_submit_queues_nothing_in_the_broker`,
  `test_redis_failure_on_submit_leaves_nothing_pinned` (script never ran → no pin, no conv:
  the old "Known gap" is gone).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `api/tests` → PASS.
- [ ] **Step 5:** The end-to-end test now needs the dispatcher: mark it
  `pytest.mark.skip(reason="re-enabled in Task 5")` with that exact reason.
- [ ] **Step 6:** Epic plan: delete the "Known gaps" bullet about `not_started`. `make
  api-types`, `make check`, commit `feat(be): queue conversions per session`.

### Task 4: Scheduler process with a lock

**Files:**
- Create: `scheduler/pyproject.toml` (package `convertly-scheduler`, module
  `convertly_scheduler`, script `convertly-scheduler = "convertly_scheduler.main:run"`, deps
  `convertly-core`, `redis`, `taskiq`, `taskiq-redis`), `scheduler/convertly_scheduler/{__init__,main,lock,loop}.py`,
  `scheduler/Dockerfile` (copy of `api/Dockerfile` with `--extra scheduler` and
  `CMD ["convertly-scheduler"]`), `scheduler/tests/{conftest,test_lock,test_loop}.py`
- Modify: `src/backend/pyproject.toml` (member, source, extra `scheduler`, `testpaths`,
  `--cov=convertly_scheduler`), both compose files (service `scheduler`, one replica,
  `depends_on: redis: service_healthy`, same env and storage volume as the worker; dev gets the
  same `develop.watch` block as the worker), `.github/dependabot.yml` (docker directories +
  `/src/backend/scheduler`), `src/backend/AGENTS.md` (layout table row and "they never import
  each other"), root `AGENTS.md` (diagram and service list). `.github/CODEOWNERS` needs no
  change: `/src/backend/` already covers the new member.

**Interfaces:**
- `lock.acquire(redis, holder: str, *, ttl_ms: int) -> bool` (`SET scheduler:lock holder NX PX`),
  `lock.renew(redis, holder, *, ttl_ms) -> bool` (Lua: `PEXPIRE` only if the value is
  `holder`), `lock.release(redis, holder) -> None` (Lua: `DEL` only if `holder`).
  `keys.SCHEDULER_LOCK: Final = "scheduler:lock"`.
- `loop.run(redis, *, jobs: Sequence[Periodic], holder: str, stop: asyncio.Event) -> None`:
  waits for the lock, then every `SCHEDULER_TICK_SECONDS` renews it and runs each due
  `Periodic`; a failed renewal stops all jobs and goes back to waiting.
  `@dataclass(frozen=True, slots=True) class Periodic: name: str; every_seconds: float; run: Callable[[], Awaitable[None]]`.
  An exception in one job is logged (`logger.exception`) and does not stop the loop.
- `main.run() -> None`: configures logging, builds Redis (same timeouts as API/worker), the
  brokers per queue, the `Periodic` list (empty in this task), handles SIGTERM by setting
  `stop`, releases the lock on exit.

- [ ] **Step 1: Failing tests:** `test_only_one_holder_gets_the_lock`,
  `test_renew_fails_for_another_holder`, `test_second_loop_waits_for_the_lock` (two loops on
  one fakeredis, a counting job: only one holder's counter moves),
  `test_lost_lock_stops_the_loop` (delete the lock key mid-run → jobs stop running until it is
  re-acquired), `test_a_failing_job_does_not_stop_the_others`.
- [ ] **Step 2: Run** `uv run pytest -n 0 --no-cov scheduler/tests` → FAIL. **Step 3:
  Implement**, `uv sync --all-extras`. **Step 4:** PASS.
- [ ] **Step 5:** Add the settings `SCHEDULER_TICK_SECONDS`, `SCHEDULER_LOCK_SECONDS` to
  `Settings` and `.env.example`; `redis-keys.md` §9 `scheduler:lock` value is the holder id
  (`hostname:pid:uuid`). `docker compose config` is valid for both files. `make check`, commit
  `feat(be): add the scheduler process and its lock`.

### Task 5: Fair dispatcher

**Files:**
- Create: `scheduler/convertly_scheduler/dispatcher.py`, `scheduler/tests/test_dispatcher.py`
- Modify: `scheduler/convertly_scheduler/main.py` (register it), `integration_tests/test_end_to_end.py`
  (un-skip; drive dispatcher then worker), `core/convertly_core/infra/scripts.py`

**Interfaces:**
- Consumes: Task 2 keys, `START` attempt rule, `Job.attempt`.
- `async def free_slots(redis, queue: str) -> int` — live `worker:{id}` with
  `queues == queue`, sum of `concurrency`, minus `pending + lag` of the `workers` group of
  `queue:{queue}` (`XINFO GROUPS`; no stream or group → in flight 0; `lag` nil → `XLEN`),
  floored at 0.
- `async def dispatch(redis, storage, brokers: Mapping[str, AsyncBroker], *, queue: str) -> int`
  — up to `free_slots` times: `LINDEX pending:{queue}:sessions 0` → owner;
  `LINDEX pending:{queue}:{owner} 0` → conv id; build the `Job` (source path from the source
  file's `sha256`, `out_dir = storage.work_dir(id)`, `attempt = conv.attempts + 1`) and kick it
  under `CONVERT_TASK`; then `scripts.ADVANCE` (Lua: `LPOP` the session list only if its head
  is still that id; then `LMOVE sessions sessions LEFT RIGHT`, or `LREM` the owner when its
  list is empty). A conv that is gone or no longer `not_started` is advanced past without a
  kick. Returns the number kicked.
- `async def write_positions(redis, *, queue: str, limit: int = 1000) -> None` — position of
  the `i`-th conversion of the session at rotation index `r` among `n` sessions is
  `i * n + r + 1`; `HSET conv:{id} queue_position`, for at most `limit` conversions; `HDEL`
  it in `START`.
- `ConversionOut.queue` becomes `{"name": str, "position": int | None}` (issue #47 shape;
  `estimated_start` comes later).

- [ ] **Step 1: Failing tests:** `test_no_free_slots_dispatches_nothing`,
  `test_free_slots_counts_live_workers_of_that_queue_only`,
  `test_dispatch_interleaves_sessions` (session A 5 jobs, B 1 job, 2 slots → A1, B1 kicked),
  `test_kick_without_advance_runs_the_job_once` (kick, skip advance, dispatch again → two
  messages with the same attempt; run both through `tasks.process` → one result),
  `test_a_cancelled_queued_job_is_skipped`, `test_positions_follow_the_rotation`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4:** PASS, and the end-to-end test
  passes again.
- [ ] **Step 5:** `redis-keys.md` §7: `queue:fast` is written by the scheduler only (remove
  "for now the API writes"), `pending:*` lists as built, `queue_position` field. `make
  api-types`, `make check`, commit `feat(be): dispatch jobs fairly across sessions`.

### Task 6: Requeue the jobs of dead workers

**Files:**
- Create: `scheduler/convertly_scheduler/recovery.py`, `scheduler/tests/test_recovery.py`
- Modify: `scheduler/convertly_scheduler/main.py`, `worker/convertly_worker/heartbeat.py`,
  `worker/convertly_worker/app.py`

**Interfaces:**
- `async def recover_lost_jobs(redis) -> int` — for each `convs:running` member whose
  `worker:{conv.worker}` does not exist: `FINISH cancelled` when its `cancel` flag is set (a
  cancelled job is never requeued); otherwise `REQUEUE` (`worker=None`) while
  `attempts < JOB_MAX_ATTEMPTS`, else `FINISH failed` with code `conversion_failed`, message
  `"The worker running this conversion stopped {attempts} times."`. Returns how many it moved.
  Runs every `CLEANUP_INTERVAL_SECONDS`.
- Heartbeat: `worker:{id}` gets `current_jobs` (JSON list of conv ids; `queues` stays `fast`
  until Task 10 makes it `settings.worker_queue`); `tasks.process` adds/removes its id in a process-local set the heartbeat reads.
  The worker id passed to `tasks.process` is the heartbeat's id (`state.worker_id`).

- [ ] **Step 1: Failing tests:** `test_lost_job_is_requeued_once` (dead worker → status
  `not_started`, pending head, a second `recover_lost_jobs` → 0), `test_job_of_a_live_worker_is_left_alone`,
  `test_lost_cancelled_job_is_cancelled_not_requeued`, `test_a_job_lost_too_often_fails`,
  `test_heartbeat_lists_current_jobs`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4:** PASS.
- [ ] **Step 5:** `redis-keys.md` §9 `current_jobs` built. `make check`, commit
  `feat(be): requeue jobs whose worker died`.

### Task 7: Cancellation

**Files:**
- Create: `core/convertly_core/framework/cancel.py`, `core/tests/framework/test_cancel.py`
- Modify: `core/convertly_core/errors.py` (`ConversionCancelledError`, code `cancelled`),
  `core/convertly_core/framework/process.py`, `core/convertly_core/framework/converter.py`,
  `core/convertly_core/engine/jobs.py`, `core/tests/framework/test_process.py`,
  `worker/convertly_worker/tasks.py`, `api/convertly_api/conversions/{service,router,repository}.py`,
  `api/tests/test_conversions.py`, `worker/tests/test_tasks.py`

**Interfaces:**
- `cancel.py`: `type CancelCheck = Callable[[], bool]`;
  `cancel_scope(check: CancelCheck | None) -> contextlib.AbstractContextManager[None]`
  (sets a `ContextVar`); `raise_if_cancelled() -> None` (raises `ConversionCancelledError`).
- `run_tool`: waits with `communicate(timeout=0.25)` in a loop until done or the overall
  timeout; on a cancelled check it kills the tree and raises `ConversionCancelledError`.
- `Converter.report_progress` calls `raise_if_cancelled()` first.
- `run_job(job, *, secrets=None, progress=None, cancelled: CancelCheck | None = None)` enters
  `cancel_scope(cancelled)` around `convert`; `convert` checks before the converter runs and
  before placing the output.
- Worker: a `threading.Event` set by an asyncio task that polls `HGET conv:{id} cancel` every
  `CANCEL_POLL_SECONDS`; `cancelled=event.is_set`. `ConversionCancelledError` →
  `FINISH cancelled`. `START` returning `-1` → `FINISH cancelled` without running.
- API: `DELETE /api/v1/conversions/{id}` → `scripts.CANCEL` (Lua): `not_started` → `FINISH
  cancelled` body (unpin, `LREM` pending), returns `"cancelled"`; `in_progress` → `HSET cancel
  1`, returns `"requested"`; final → returns the status. Router: `200` with the conversion for
  `cancelled` and final statuses, `202` for `requested`. Another session's id → `404`.
  `ConversionOut` gains `cancel_requested: bool`.

- [ ] **Step 1: Failing core tests:** `test_run_tool_kills_the_tree_when_cancelled` (a
  `sys.executable -c "import time; time.sleep(30)"` child; check flips after 0.2 s; raises
  `ConversionCancelledError` in under 2 s), `test_report_progress_raises_when_cancelled`,
  `test_run_job_without_a_check_never_cancels`.
- [ ] **Step 2: Failing worker and API tests:** `test_cancel_flag_stops_a_running_job`
  (monkeypatched `run_job` that reports progress in a loop; set `cancel` → status
  `cancelled`, pin removed, work dir gone), `test_cancelled_before_start_never_runs`,
  `test_delete_cancels_a_queued_conversion` (`200`, `cancelled`, pending list empty, pin gone),
  `test_delete_asks_a_running_conversion_to_stop` (`202`, `cancel_requested` true),
  `test_delete_is_idempotent`, `test_delete_of_another_session_is_404`.
- [ ] **Step 3: Run** → FAIL. **Step 4: Implement**; add `CANCEL_POLL_SECONDS`. **Step 5:** PASS.
- [ ] **Step 6:** `redis-keys.md` `cancel` field in use; `make api-types`, `make check`,
  commit `feat(shared): cancel conversions`.

### Task 8: Idempotency-Key

**Files:**
- Modify: `api/convertly_api/conversions/{router,service,repository}.py`,
  `api/convertly_api/common/errors.py`, `core/convertly_core/infra/keys.py`,
  `api/tests/test_conversions.py`

**Interfaces:**
- `keys.idem(owner: str, key: str) -> str`.
- `ErrorCode.IDEMPOTENCY_KEY_REUSED = "idempotency_key_reused"`,
  `ErrorCode.REQUEST_IN_PROGRESS = "request_in_progress"`, both `409`.
- Header `Idempotency-Key`: 1–255 printable ASCII, else `400` `invalid_field` with target
  `{type: header, name: Idempotency-Key}`. Body hash: SHA-256 of
  `json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))`.
- `repository.claim_idempotency(redis, owner, key, body_hash, *, ttl_ms) -> tuple[Literal["new", "reused", "in_progress", "done"], str | None]`
  (Lua: absent → `HSET state processing body_hash`, `PEXPIRE` → `new`; different hash →
  `reused`; `processing` → `in_progress`; `done` → `("done", conv_id)`).
  `complete_idempotency(...)` sets `done` + `conv_id`; on any failure of the submit the key is
  deleted so a retry can succeed.
- A replay returns `202` with the stored conversion and the same `Location`.

- [ ] **Step 1: Failing tests:** `test_same_key_returns_the_same_conversion` (one conv in
  Redis), `test_same_key_other_body_is_409_reused`, `test_same_key_while_running_is_409_in_progress`
  (pre-seed `processing`), `test_failed_submit_frees_the_key`, `test_keys_are_per_session`,
  `test_bad_key_is_400`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement**; add `IDEMPOTENCY_TTL_SECONDS`. **Step 4:** PASS.
- [ ] **Step 5:** `make api-types`, `make check`, commit
  `feat(shared)!: add idempotency keys to conversions` with a `BREAKING CHANGE:` footer
  (two new error codes).

### Task 9: Result reuse within a session

**Files:**
- Modify: `core/convertly_core/infra/keys.py`, `core/convertly_core/infra/records.py` (pure
  helper), `api/convertly_api/conversions/service.py`, `api/tests/test_conversions.py`,
  `core/tests/infra/test_records.py`

**Interfaces:**
- `keys.reuse(owner: str, reuse_key: str) -> str`.
- `records.reuse_key(*, sha256: str, target: str, options: Mapping[str, JsonValue], converter: str, version: str) -> str`
  — SHA-256 hex of the canonical JSON of those five; `version = convertly_core.__version__`.
- `submit`: computes `reuse_key`, stores it on the record (the worker's `SUCCEED` writes the
  `reuse:` key, Task 2). Before creating anything: `GET reuse:{owner}:{key}` → if that
  conversion is `succeeded`, owned by this session and its `result_file` exists, return it
  (`202`, its `Location`); otherwise go on and create a new one.

- [ ] **Step 1: Failing tests:** `test_reuse_key_ignores_option_order`,
  `test_reuse_key_changes_with_the_version`, `test_repeat_request_returns_the_earlier_result`
  (seed via the worker's `SUCCEED`; second `POST` → same id, nothing pending),
  `test_no_reuse_across_sessions`, `test_no_reuse_once_the_result_expired`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4:** PASS.
- [ ] **Step 5:** `redis-keys.md` `reuse:` built. `make check`, commit
  `feat(be): reuse earlier results within a session`.

### Task 10: Slow queue and worker images

**Files:**
- Modify: `core/convertly_core/framework/converter.py` (`queue` ClassVar),
  `core/convertly_core/engine/conversion.py` (`CheckedConversion.queue`),
  `api/convertly_api/conversions/service.py`, `core/convertly_core/infra/keys.py`
  (`QUEUE_SLOW`, `queue_stream(queue: str) -> str`), `worker/convertly_worker/{app,main,heartbeat}.py`,
  `worker/Dockerfile` (stages `fast` and `slow`; `slow` adds the commented apt line's place),
  both compose files (`worker` builds `target: fast`, new `worker-slow` builds `target: slow`
  with `WORKER_QUEUE: slow`), `scheduler/convertly_scheduler/main.py` (brokers for both)
- Test: `core/tests/engine/test_validation.py`, `api/tests/test_conversions.py`,
  `worker/tests/test_worker.py`

**Interfaces:**
- `Converter.queue: ClassVar[Literal["fast", "slow"]] = "fast"`; `CheckedConversion.queue: str`.
- Queue choice in `submit`: `"slow"` if `checked.queue == "slow"` or
  `source.size >= settings.slow_queue_min_size`, else `"fast"`.
- Worker broker: `queue_name=keys.queue_stream(settings.worker_queue)`; the heartbeat's
  `queues` field becomes `settings.worker_queue`, so `free_slots` (Task 5) counts slow workers
  for `slow` only.

- [ ] **Step 1: Failing tests:** `test_checked_conversion_carries_the_converter_queue`,
  `test_large_input_goes_to_the_slow_queue`, `test_slow_converter_goes_to_the_slow_queue`,
  `test_worker_serves_the_configured_queue`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement**; add `SLOW_QUEUE_MIN_SIZE`, `WORKER_QUEUE`
  (`Literal["fast", "slow"]`). **Step 4:** PASS.
- [ ] **Step 5:** `docker compose -f docker-compose.yml config` and the prod file are valid;
  `docker build --target slow -f src/backend/worker/Dockerfile src/backend` succeeds.
  `redis-keys.md` §7 `queue:slow` built. `make check`, commit
  `feat(be): add the slow queue and worker images`.

### Task 11: Cleanup in the scheduler

**Files:**
- Create: `scheduler/convertly_scheduler/cleanup.py`, `scheduler/tests/test_cleanup.py`
- Modify: `scheduler/convertly_scheduler/main.py`, `core/convertly_core/infra/storage.py`
  (`blob_paths() -> Iterator[tuple[str, float]]` (sha, mtime), `work_dirs() -> Iterator[tuple[str, float]]`,
  `remove_work_dir(name: str) -> None`, `stale_temp_files(older_than: float) -> Iterator[Path]`),
  `core/tests/infra/test_storage.py`

**Interfaces:**
- Consumes: `RELEASE_FILE` (Task 1), `FINISH` / conversion records (Task 2).
- `async def sweep_expired_files(redis, *, now: int, batch: int = 500) -> int` — `ZRANGEBYSCORE
  files:expiry -inf now LIMIT 0 batch`; first drops stale pins (pin whose `conv:{id}` is gone
  or finished), then `RELEASE_FILE` with `owner=None`; pinned files stay. Returns released count.
- `async def delete_orphan_blobs(redis, storage, *, now: int) -> int` — members of
  `blobs:orphan` with score `<= now - BLOB_GRACE_SECONDS*1000`; Lua `CLAIM_ORPHAN` (`refs <= 0`
  or no blob hash → `DEL blob:{sha}`, `ZREM`, return 1) then `storage.delete(sha)`; logs the
  bytes freed.
- `async def remove_dead_work_dirs(redis, storage, *, now: int) -> int` — a work dir older than
  the grace whose conversion is not `in_progress` with a live worker.
- `async def reconcile(redis, storage, *, now: int) -> int` — hourly: blob files older than the
  grace with no `blob:{sha}` key are deleted; `blob:` hashes with `refs <= 0` missing from
  `blobs:orphan` are added; temp files older than the grace are deleted.
- Registered as `Periodic`s: sweep, orphans, work dirs and `recover_lost_jobs` every
  `CLEANUP_INTERVAL_SECONDS`; `reconcile` every `RECONCILE_INTERVAL_SECONDS`.

- [ ] **Step 1: Failing tests:** `test_expired_unpinned_file_is_released`,
  `test_pinned_expired_file_waits_for_its_conversion` (pinned by a queued conv → kept; conv
  finishes → next sweep releases it), `test_stale_pin_is_dropped`,
  `test_orphan_blob_is_deleted_after_the_grace` (before the grace: file still on disk),
  `test_reused_orphan_is_not_deleted` (`TAKE_FILE` in between → kept),
  `test_shared_blob_survives_one_release` (#46 acceptance), `test_reconcile_deletes_unknown_blobs`,
  `test_reconcile_requeues_a_leaked_zero_ref_blob`, `test_dead_work_dir_is_removed`,
  `test_live_work_dir_is_kept`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement**; add `CLEANUP_INTERVAL_SECONDS`,
  `RECONCILE_INTERVAL_SECONDS`, `BLOB_GRACE_SECONDS`. **Step 4:** PASS.
- [ ] **Step 5:** `redis-keys.md` §5 "not yet swept" removed. Epic plan: delete the Known gaps
  bullet about `blobs:orphan`. `make check`, commit `feat(be): clean up expired files and blobs`.

### Task 12: Worker message versions and graceful shutdown

**Files:**
- Modify: `worker/convertly_worker/{tasks,app,main}.py`, both compose files,
  `worker/tests/test_tasks.py`, `worker/tests/test_worker.py`

**Interfaces:**
- `tasks.process(..., broker: AsyncBroker)`: a payload whose `schema_version` is an `int`
  greater than `JOB_SCHEMA_VERSION` is re-kicked unchanged on the same queue after a 5 s
  `asyncio.sleep` and logged as a warning; any other invalid payload is dropped as today.
- `main.run`: `WorkerArgs(..., wait_tasks_timeout=settings.worker_shutdown_seconds)`.
- Compose: `stop_grace_period` of `worker` and `worker-slow` = `WORKER_SHUTDOWN_SECONDS + 30 s`
  (`330s`). A job cut off anyway is recovered by Task 6.

- [ ] **Step 1: Failing tests:** `test_newer_schema_version_goes_back_on_the_queue`
  (InMemoryBroker records one re-kick with the same payload),
  `test_malformed_payload_is_dropped` (kept), `test_worker_waits_for_running_tasks_on_shutdown`
  (the `WorkerArgs` passed to `run_worker` carry `wait_tasks_timeout == 300`).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement**; add `WORKER_SHUTDOWN_SECONDS`. **Step 4:** PASS.
- [ ] **Step 5:** `make check`, commit `feat(be): requeue unknown job versions and drain on stop`.

### Task 13: Docker acceptance run (manual, needs Docker)

Not CI: CI has no Redis. Run against `docker compose up -d --build --scale worker=2` and write
the outcome into the epic plan's Phase 2 Acceptance list.

- [ ] Upload a PNG, convert to `jpg`, poll, download (the Phase 1 smoke test).
- [ ] Queue 20 jobs, `docker compose restart redis`: all 20 finish.
- [ ] Start a long job (a test converter or a big image), `docker compose kill` its worker:
  another worker finishes it after the heartbeat TTL; `attempts` is 2.
- [ ] `docker compose stop worker` during a job: the job finishes first.
- [ ] `docker compose up -d --scale scheduler=2`: the second logs that it waits for the lock;
  no conversion has two results.
- [ ] Tick the Phase 2 boxes in the epic plan, commit `docs: record phase 2 acceptance run`.
