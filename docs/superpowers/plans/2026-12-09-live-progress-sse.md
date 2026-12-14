# Live progress over SSE Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-10 | 2026-12-10 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stream every conversion's queue position, live percentage and one terminal event to the browser over SSE, one connection per session.

**Architecture:** Every status change already goes through a Lua script; each script now also appends an event to `conv:{id}:events` and `session:{owner}:events`, and a new `PROGRESS` script carries throttled worker reports. The API runs one `StreamReader` per process (one Redis connection, `XREAD BLOCK 1000`) that fans entries out to per-client queues; two `EventSourceResponse` endpoints turn them into `snapshot` / `progress` / `done` events.

**Tech Stack:** Python 3.14, FastAPI 0.165 (`fastapi.sse`), redis-py asyncio, Redis Streams + Lua, fakeredis for tests, nginx.

**Spec:** [`docs/superpowers/specs/2026-12-09-live-progress-sse-design.md`](../specs/2026-12-09-live-progress-sse-design.md)

## Global Constraints

- Public `stage` values: `queued`, `converting`, `packaging`, `succeeded`, `failed`, `cancelled`; the converter's own step goes in `step`.
- Throttle: one progress write per 250 ms **and** at least 1 % change; a change of `stage` or `step` is never throttled.
- Streams: `XADD … MAXLEN ~ 1000`; `conv:{id}:events` expires at the conversion's `expires_at`; `session:{owner}:events` gets `PEXPIRE` of `SESSION_TTL_SECONDS` × 1000 on every write.
- SSE: `retry: 3000`; `: ping` every 15 s and `X-Accel-Buffering: no` come from FastAPI's `EventSourceResponse` itself (`fastapi.sse._PING_INTERVAL = 15.0`, `routing.py` sets the header) — do not add them by hand.
- Reader: `XREAD BLOCK 1000`, its **own** Redis client (socket timeout above the block time), one per API process.
- No support for old hashes or mixed-version deploys (spec non-goal): change stage values freely.
- Backend rules from `src/backend/AGENTS.md`: keys from `convertly_core.infra.keys`, every key a script touches in `KEYS`, records via `convertly_core.infra.records`, `router / service / repository / schemas` per API domain, settings imported as the singleton, tests on fakeredis, `uv run pytest`, `uv run ruff check`, `uv run ty check`.
- Commits: Conventional Commits with scope `be` / `shared`, e.g. `feat(be): …`; never `--no-verify`; re-stage files the hooks fix (they also regenerate `docs/openapi.json` and `schema.d.ts`).

## Review Focus

1. A progress report that arrives after `SUCCEED`/`FINISH`/`REQUEUE`, or from a worker that lost its lease → changes nothing, writes no event (Task 1 test `test_progress_after_finish_is_ignored`).
2. A client that connects after the conversion finished, with the `done` entry already trimmed → still gets `done` (Task 7 test `test_late_client_gets_done_without_stream_entry`).
3. An entry written between the client's catch-up read and its registration with the reader → delivered exactly once (Task 6 test `test_entry_between_catch_up_and_join_is_delivered_once`).
4. A `Last-Event-ID` that is garbage or no longer in the stream → snapshot, not a 4xx and not a silent gap (Task 7 test `test_unknown_last_event_id_gets_snapshot`).
5. A client that stops reading (stalled tab) → its stream is closed, the reader and other clients keep going (Task 6 test `test_slow_subscriber_is_dropped`).

---

## File structure

| File | Responsibility |
|---|---|
| `core/convertly_core/infra/keys.py` | + `conv_events(conv_id)`, `session_events(owner)` |
| `core/convertly_core/infra/records.py` | + `ProgressStage`; `ConversionRecord.stage: ProgressStage \| None`, + `step` |
| `core/convertly_core/infra/scripts.py` | + `EMIT_FN`, `PROGRESS`, `progress_args`; events in `START`, `SUCCEED`, `FINISH`, `CANCEL`, `REQUEUE`; helpers gain the stream keys |
| `api/convertly_api/conversions/repository.py` | `_CREATE_CONVERSION` writes `stage=queued` and a `queued` event |
| `api/convertly_api/conversions/schemas.py` | + `StageOut`; `ProgressOut` gets `step`, nullable `percent`; `ConversionOut.progress` always set |
| `scheduler/convertly_scheduler/dispatcher.py` | `_SET_POSITION` emits `queued` only on change |
| `worker/convertly_worker/progress.py` (new) | `to_public`, `Throttle`, `ProgressReporter` |
| `worker/convertly_worker/tasks.py` | passes the reporter to `run_job`, reports `packaging` |
| `api/convertly_api/events/` (new) | `schemas.py`, `reader.py`, `repository.py`, `service.py`, `router.py` |
| `api/convertly_api/main.py`, `router.py` | reader in `lifespan`; include the events router |
| `src/nginx/default.conf.template` | `events` location |
| `docs/info/redis-keys.md` | §2 hash fields, §8 streams built |

Stream entries hold these raw fields (empty values omitted): `event` (`progress` \| `done`), `conversion_id`, `stage`, `step`, `percent`, `queue_position`, `status`, `result_file`, `errors` (JSON list).

---

### Task 1: Event emission in the non-terminal scripts, and `PROGRESS`

**Files:**
- Modify: `core/convertly_core/infra/keys.py`, `core/convertly_core/infra/records.py`, `core/convertly_core/infra/scripts.py`
- Modify (callers of changed helpers): `worker/convertly_worker/tasks.py` (`start_args`, `requeue_args`), `scheduler/convertly_scheduler/recovery.py` (`requeue_args`)
- Test: `core/tests/infra/test_scripts.py`, `core/tests/infra/test_keys.py`, `core/tests/infra/test_records.py`

**Interfaces:**
- Produces:
  - `keys.conv_events(conv_id: str) -> str` → `"conv:{id}:events"`; `keys.session_events(owner: str) -> str` → `"session:{owner}:events"`
  - `records.ProgressStage(StrEnum)`: `QUEUED="queued"`, `CONVERTING="converting"`, `PACKAGING="packaging"`
  - `ConversionRecord.stage: ProgressStage | None`, `ConversionRecord.step: str | None = None`
  - `scripts.EVENTS_MAXLEN: Final = 1000`, `scripts.EMIT_FN` (Lua, below)
  - `scripts.event_keys(conv: ConversionRecord) -> list[str]` → `[conv_events, session_events]`
  - `scripts.session_ttl_ms() -> str` (reads `settings.session_ttl_seconds`)
  - `start_args(conv: ConversionRecord, *, attempt: int, worker: str, now: int)` (was `conv_id`)
  - `scripts.PROGRESS`, `progress_args(conv: ConversionRecord, *, worker: str, stage: ProgressStage, step: str | None, percent: int) -> tuple[list[str], list[str]]`

`EMIT_FN`, embedded by every script that emits (the session TTL travels in ARGV, the stream keys in KEYS):

```lua
local function emit(conv_key, conv_events, session_events, session_ttl_ms, fields)
  redis.call('XADD', conv_events, 'MAXLEN', '~', 1000, '*', unpack(fields))
  local expires_at = redis.call('HGET', conv_key, 'expires_at')
  if expires_at then redis.call('PEXPIREAT', conv_events, expires_at) end
  redis.call('XADD', session_events, 'MAXLEN', '~', 1000, '*', unpack(fields))
  redis.call('PEXPIRE', session_events, session_ttl_ms)
end
```

Script changes (stream keys appended to `KEYS`, session TTL appended to `ARGV`):
- `START`: `HSET … 'stage','converting','percent',0`, `HDEL step`; emit `progress` / `converting` / percent 0.
- `REQUEUE`: `HSET stage queued`, `HDEL worker percent step started_at` (stage is no longer deleted); emit `progress` / `queued`.
- `PROGRESS` (new). KEYS: `conv:{id}`, the two streams. ARGV: conv id, worker, stage, step (`''` = none), percent, session TTL. If `holds(KEYS[1], worker)` is false return 0; else `HSET stage percent`, set or `HDEL step`, emit `progress`, return 1.

- [ ] **Step 1: Write the failing tests** in `core/tests/infra/test_scripts.py` (use the existing `redis` fixture; read streams with `redis.xrange`):
  - `test_start_emits_converting`: after `START`, both streams hold one entry `{event: progress, conversion_id: c1, stage: converting, percent: "0"}`; the hash has `stage == "converting"`; `redis.pttl(conv_events) > 0`.
  - `test_requeue_emits_queued`: after `START` then `REQUEUE`, the hash has `stage == "queued"` and no `percent`/`step`; last entry of both streams has `stage: queued`.
  - `test_progress_writes_hash_and_streams`: `PROGRESS` with `stage=converting, step="encode", percent=42` returns 1, hash has those values, both streams' last entry equals them.
  - `test_progress_after_finish_is_ignored` (Review Focus 1): parametrize over "after `FINISH`", "after `REQUEUE`", "other worker"; `PROGRESS` returns 0, hash unchanged, stream length unchanged.
  - `test_session_stream_ttl_follows_session`: after any emit, `redis.pttl(session_events)` is within 1 s of `SESSION_TTL_SECONDS * 1000`.
  - `test_event_stream_is_capped`: 1 200 `PROGRESS` calls leave `XLEN` ≤ 1 100 on both streams (approximate trimming).
  - `test_keys.py`: the two new key builders; `test_records.py`: `stage`/`step` round-trip through `to_hash`/`from_hash`.
- [ ] **Step 2: Run** `uv run pytest core/tests/infra -n 0` — expected: the new tests FAIL (missing names).
- [ ] **Step 3: Implement** the keys, `ProgressStage`, `step`, `EMIT_FN`, `PROGRESS`, `progress_args`, `event_keys`, `session_ttl_ms`, and the `START`/`REQUEUE` changes; update `start_args`/`requeue_args` and their callers in worker and scheduler.
- [ ] **Step 4: Run** `uv run pytest` (whole workspace) — expected: PASS, including existing worker/scheduler tests.
- [ ] **Step 5: Commit** `feat(be): emit progress events from the conversion scripts`

### Task 2: `done` events from the terminal scripts

**Files:**
- Modify: `core/convertly_core/infra/scripts.py` (`SUCCEED`, `FINISH`, `CANCEL`, their `*_args`)
- Test: `core/tests/infra/test_scripts.py`

**Interfaces:**
- Consumes: `EMIT_FN`, `event_keys`, `session_ttl_ms` (Task 1).
- Produces: `succeed_args`, `finish_args`, `cancel_args` keep their signatures; their KEYS/ARGV gain the streams and TTL, so callers (worker, scheduler, API) need no change.

Script changes:
- `SUCCEED`: KEYS become `conv, <5 TAKE_FILE keys>, pins, running, conv_events, session_events[, reuse]` (the optional reuse key moves to `KEYS[11]`); the session TTL is inserted in ARGV right before the TAKE_FILE arguments (`unpack(ARGV, 11)`). Stops writing `stage`; writes `percent 100`, `HDEL step`. Emits `{event: done, status: succeeded, result_file}`.
- `FINISH`: KEYS + two streams, ARGV + TTL; emits `{event: done, status, errors}` (the JSON already in `ARGV[4]`). Stops nothing else.
- `CANCEL`: only the queued branch emits `{event: done, status: cancelled, errors: "[]"}`; `requested` and finished branches emit nothing.

- [ ] **Step 1: Write the failing tests:**
  - `test_succeed_emits_done`: entry `{event: done, status: succeeded, result_file: <id>}` on both streams; with a reuse key the `reuse:` key is still set (KEYS order).
  - `test_finish_emits_done_with_errors`: `failed` with one `StoredError` → `errors` field decodes to that list.
  - `test_cancel_queued_emits_done_running_does_not`: queued → one `done/cancelled`; running → no new entry.
  - `test_finish_without_lease_emits_nothing`: `FINISH` returning 0 leaves the streams unchanged.
- [ ] **Step 2: Run** `uv run pytest core/tests/infra/test_scripts.py -n 0` — expected: new tests FAIL.
- [ ] **Step 3: Implement** the script and helper changes.
- [ ] **Step 4: Run** `uv run pytest` — expected: PASS (worker, scheduler and API tests use the helpers unchanged).
- [ ] **Step 5: Commit** `feat(be): emit a done event whenever a conversion ends`

### Task 3: `queued` events on submit and on queue moves; public stage in the API

**Files:**
- Modify: `api/convertly_api/conversions/repository.py` (`_CREATE_CONVERSION`, `create_conversion`), `api/convertly_api/conversions/service.py` (record gets `stage=ProgressStage.QUEUED`), `api/convertly_api/conversions/schemas.py`
- Modify: `scheduler/convertly_scheduler/dispatcher.py` (`_SET_POSITION`, `write_positions`)
- Test: `api/tests/test_conversions.py`, `scheduler/tests/test_dispatcher.py`

**Interfaces:**
- Consumes: `EMIT_FN`, `keys.conv_events`, `keys.session_events`, `session_ttl_ms` (Task 1).
- Produces:
  - `conversions.schemas.StageOut(StrEnum)`: the six public stages.
  - `ProgressOut(stage: StageOut, step: str | None, percent: int | None)`; `ConversionOut.progress: ProgressOut` (no longer optional).
  - `ProgressOut.of(record: ConversionRecord) -> ProgressOut`: terminal status → `stage = status`, `percent = 100` for `succeeded`, else `record.percent`; otherwise `record.stage`, `record.step`, `record.percent`. Task 5 reuses it.

`_CREATE_CONVERSION` gains KEYS `conv_events`, `session_events` and ARGV session TTL, emits `{event: progress, conversion_id, stage: queued}` after the `HSET`. `_SET_POSITION` gains KEYS of both streams and ARGV conv id + TTL; it emits `{event: progress, stage: queued, queue_position}` only when `HGET queue_position` differs from the new one. `write_positions` already knows each conversion's owner (`sessions[r]`).

- [ ] **Step 1: Write the failing tests:**
  - `api/tests/test_conversions.py::test_submit_emits_queued_event`: after `POST /api/v1/conversions`, `redis.xrange(conv_events)` has one `queued` entry and the response has `progress == {"stage": "queued", "step": None, "percent": None}`.
  - `::test_finished_conversion_reports_status_as_stage`: a record set to `succeeded` returns `progress.stage == "succeeded"`, `percent == 100`.
  - `scheduler/tests/test_dispatcher.py::test_write_positions_emits_only_on_change`: two `write_positions` calls with the same order add one entry per conversion; after a head is removed, the rest get one more entry each with the new `queue_position`.
- [ ] **Step 2: Run** `uv run pytest api/tests/test_conversions.py scheduler/tests/test_dispatcher.py -n 0` — expected: FAIL.
- [ ] **Step 3: Implement** the Lua and schema changes; regenerate the contract with `uv run python -m convertly_api.export_openapi` (or let the hook do it) and `make api-types` from the repo root.
- [ ] **Step 4: Run** `uv run pytest` — expected: PASS.
- [ ] **Step 5: Commit** `feat(shared): report the public progress stage and queue moves` (includes `docs/openapi.json` and `src/frontend/src/lib/api/schema.d.ts`)

### Task 4: Worker progress reporter

**Files:**
- Create: `worker/convertly_worker/progress.py`
- Modify: `worker/convertly_worker/tasks.py` (`_run_cancellable`, `_succeed`)
- Test: `worker/tests/test_progress.py`, `worker/tests/test_tasks.py`

**Interfaces:**
- Consumes: `PROGRESS`, `progress_args`, `ProgressStage` (Task 1); core `Progress`, `ProgressCallback`.
- Produces:
  - `to_public(report: Progress) -> tuple[ProgressStage, str | None, int]`: core `start` → `(CONVERTING, None, 0)`, `done` → `(CONVERTING, None, 100)`, any other stage `s` → `(CONVERTING, s, round(fraction * 100))`.
  - `@dataclass class Throttle` with `interval: float = 0.25`, `min_step: int = 1`, `def admit(self, stage: ProgressStage, step: str | None, percent: int, now: float) -> bool`: True on the first call or when `(stage, step)` changed; otherwise True only when `now - last_sent >= interval` **and** `abs(percent - last_percent) >= min_step`. Updates its state only when it returns True.
  - `class ProgressReporter(redis: Redis, conv: ConversionRecord, worker_id: str, loop: asyncio.AbstractEventLoop, clock: Callable[[], float] = time.monotonic)`:
    - `__call__(self, report: Progress) -> None` — thread side: `to_public`, `Throttle.admit`, then `asyncio.run_coroutine_threadsafe(self._write(...), loop)`; keeps the future; a future that raises is logged at warning, never re-raised.
    - `async def packaging(self) -> None` — writes `PACKAGING`, step None, percent 100, not throttled.
    - `async def flush(self) -> None` — awaits every pending write.

In `tasks.py`: `_run_cancellable` builds the reporter (`asyncio.get_running_loop()`), passes it as `run_job(job, cancelled=…, progress=reporter)`, and calls `await reporter.flush()` after the thread returns; `_succeed` calls `await reporter.packaging()` before hashing (pass the reporter down from `_convert`).

- [ ] **Step 1: Write the failing tests** in `worker/tests/test_progress.py`:
  - `test_to_public_maps_core_stages`: parametrize `("start", 0.0) → (converting, None, 0)`, `("done", 1.0) → (converting, None, 100)`, `("encode", 0.5) → (converting, "encode", 50)`.
  - `test_throttle_drops_fast_small_updates`: with a fake clock, reports at t=0 (0 %), t=0.1 (5 %), t=0.3 (5 %), t=0.6 (5 %) admit `[True, False, True, False]`.
  - `test_throttle_passes_step_changes`: t=0 `decode` 10 %, t=0.01 `encode` 10 % → both admitted.
  - `test_reporter_writes_through_progress_script` (fakeredis, conversion started by this worker): calling the reporter from `asyncio.to_thread` then `flush()` leaves `stage/step/percent` in the hash and one stream entry per admitted report.
  - `test_reporter_swallows_redis_errors`: with a Redis whose `eval` raises `RedisError`, the call and `flush()` do not raise.
  - `worker/tests/test_tasks.py::test_conversion_reports_packaging_then_done`: running a real image job leaves `conv:{id}:events` entries in which a `converting` stage comes before a `packaging` stage, and the last entry is `event: done`, `status: succeeded`.
- [ ] **Step 2: Run** `uv run pytest worker/tests -n 0` — expected: FAIL.
- [ ] **Step 3: Implement** `progress.py` and the `tasks.py` wiring.
- [ ] **Step 4: Run** `uv run pytest` — expected: PASS.
- [ ] **Step 5: Commit** `feat(be): stream throttled worker progress to redis`

### Task 5: Event models

**Files:**
- Create: `api/convertly_api/events/__init__.py`, `api/convertly_api/events/schemas.py`
- Test: `api/tests/events/test_schemas.py`

**Interfaces:**
- Consumes: `StageOut`, `ProgressOut.of`, `ConversionOut`, `ResultOut`, `error_out`, `core_error_code` (conversions/common).
- Produces:
  - `ProgressEventOut(conversion_id: str, stage: StageOut, step: str | None, percent: int | None, queue_position: int | None)`
  - `DoneEventOut(conversion_id: str, status: ConversionStatus, result: ResultOut | None, errors: list[ErrorOut])`
  - `SnapshotOut(items: list[ConversionOut])`
  - `event_of(fields: Mapping[str, str]) -> ProgressEventOut | DoneEventOut` — `event == "done"` → `DoneEventOut` (result from `result_file`, errors decoded and mapped like `ConversionOut`), else `ProgressEventOut`. Raises `ValueError` on an unknown `event`.
  - `done_of(record: ConversionRecord) -> DoneEventOut` — for a finished record (the late-client path).
  - `type StreamEntry = tuple[str, dict[str, str]]` (entry id, fields) — shared with Tasks 6–7.

- [ ] **Step 1: Write the failing tests:** `test_event_of_progress`, `test_event_of_done_succeeded` (result `href` == `/api/v1/files/<id>/content`'s helper value), `test_event_of_done_failed_maps_error_codes`, `test_event_of_rejects_unknown_event`, `test_done_of_matches_event_of` (same output for a record and the entry its `SUCCEED` wrote).
- [ ] **Step 2: Run** `uv run pytest api/tests/events -n 0` — expected: FAIL.
- [ ] **Step 3: Implement** `schemas.py`.
- [ ] **Step 4: Run** `uv run pytest api/tests/events -n 0` — expected: PASS.
- [ ] **Step 5: Commit** `feat(be): add the progress event models`

### Task 6: The per-process stream reader

**Files:**
- Create: `api/convertly_api/events/reader.py`
- Modify: `api/convertly_api/main.py` (`lifespan`, a `reader_client(config) -> Redis` beside `redis_client`), `api/convertly_api/common/dependencies.py` (+ `ReaderDep`)
- Test: `api/tests/events/test_reader.py`

**Interfaces:**
- Consumes: `StreamEntry` (Task 5).
- Produces:
  - `class StreamReader(redis: Redis, *, block_ms: int = 1000, queue_size: int = 256)`:
    - `async def run(self) -> None` — loops until cancelled.
    - `def subscribe(self, key: str, after: str) -> Subscription` — registers synchronously.
    - `followed: set[str]` (property, for tests).
  - `class Subscription` — async iterator of `StreamEntry`; `def close(self) -> None` (idempotent, unregisters); iteration stops when the reader drops it for overflow.
  - `reader_client(config: Settings) -> Redis`: like `redis_client`, but `socket_timeout = redis_timeout_seconds + 2` (above the 1 s block).
  - `app.state.reader` set in `lifespan`, its `run()` in a task cancelled and awaited on shutdown; `ReaderDep = Annotated[StreamReader, Depends(get_reader)]`.

Reader rules:
- State: `key → cursor` and `key → set[Subscription]`. `subscribe` on a new key sets its cursor to `after`; on a followed key the cursor stays. Removing the last subscription drops the key.
- Loop: with no keys, wait on an internal `asyncio.Event` (set by `subscribe`) up to `block_ms`; else `XREAD BLOCK block_ms STREAMS <keys> <cursors>`, then for every entry advance the cursor and `put_nowait` to each subscription whose `last_id` is below the entry id (compare ids as `(ms, seq)` int tuples). `QueueFull` → the subscription is dropped and its iterator ends.
- `RedisError` / `OSError` → log, sleep with backoff (0.5 s doubling to 10 s), retry; cursors are kept.
- **Order at join (correction to the spec's wording):** the endpoint registers **first**, then catches up with `XRANGE`, then reads live entries. An entry written between the two is then either in the catch-up or after the cursor, and `last_id` drops the duplicate. Catching up first and registering second can lose entries on an already-followed key whose cursor is ahead.

- [ ] **Step 1: Write the failing tests** (fakeredis async, `block_ms=50`, reader in a `TaskGroup`):
  - `test_delivers_new_entries`: subscribe at `"0-0"`, `XADD` twice → both arrive in order.
  - `test_two_subscribers_share_one_stream`: both receive the same entry; `followed == {key}`.
  - `test_entry_between_catch_up_and_join_is_delivered_once` (Review Focus 3): a second subscriber joins a followed key with `after` below the reader's cursor; after its `XRANGE` catch-up plus live reading, every id is seen exactly once.
  - `test_slow_subscriber_is_dropped` (Review Focus 5): `queue_size=2`, never read, add 5 entries → its iteration ends; another subscriber on the same key gets all 5.
  - `test_close_unfollows_key`.
  - `test_reader_uses_one_connection`: with 200 subscriptions on 200 keys, the reader's client pool has created at most 1 connection (`len(pool._in_use_connections) + len(pool._available_connections) <= 1`).
  - `test_reader_survives_redis_error`: a client whose first `xread` raises `RedisError`, then works → entries still arrive.
- [ ] **Step 2: Run** `uv run pytest api/tests/events/test_reader.py -n 0` — expected: FAIL.
- [ ] **Step 3: Implement** `reader.py`, the client, `lifespan` and `ReaderDep`.
- [ ] **Step 4: Run** `uv run pytest api -n 0` — expected: PASS (the `client` fixture must still start the app; give it a fakeredis reader client the same way it overrides Redis).
- [ ] **Step 5: Commit** `feat(be): add one shared redis stream reader per api process`

### Task 7: SSE endpoints

**Files:**
- Create: `api/convertly_api/events/repository.py`, `events/service.py`, `events/router.py`
- Modify: `api/convertly_api/router.py` (include `events` router)
- Test: `api/tests/events/test_events.py`

**Interfaces:**
- Consumes: Tasks 5–6; `conversions.service.owned_conversion`, `conversions.repository.list_conversions`, `LIST_LIMIT`, `SessionDep`, `OptionalSessionDep`.
- Produces:
  - repository: `last_id(redis, key) -> str` (`XREVRANGE … COUNT 1`, `"0-0"` when empty); `has_entry(redis, key, entry_id) -> bool` (`XRANGE key id id`; False for an id that does not parse); `read_after(redis, key, after) -> list[StreamEntry]` (`XRANGE key (after +`).
  - service: `session_events(redis, reader, owner, last_event_id: str | None) -> AsyncIterator[ServerSentEvent]`; `conversion_events(redis, reader, record, last_event_id) -> AsyncIterator[ServerSentEvent]`.
  - router: `GET /api/v1/events` and `GET /api/v1/conversions/{conversion_id}/events`, `response_class=EventSourceResponse`, `Last-Event-ID` read as a header parameter.

Both streams follow the same sequence:
1. `subscription = reader.subscribe(key, after=…)` happens before any read (Task 6 order).
2. If `last_event_id` is set and `has_entry` → replay `read_after(last_event_id)`; no snapshot.
3. Otherwise → `snap_id = last_id(key)`, read the state, send `ServerSentEvent(event="snapshot", id=snap_id, data=SnapshotOut(...), retry=3000)`, then replay `read_after(snap_id)`.
4. Live: iterate the subscription, skipping ids not above the last id sent; each entry → `ServerSentEvent(event=…, id=entry_id, data=event_of(fields))`.
5. Always `subscription.close()` in a `finally`.

Specifics:
- `/v1/events` uses `SessionDep` (*plan's call, deviating from the spec's 401*: no error code fits "no session yet", adding one is a breaking change, and a browser that opens the stream first should simply get a session like `GET /session` gives it). Snapshot items = `list_conversions(owner, LIST_LIMIT)`. Never closes by itself.
- `/v1/conversions/{id}/events` uses `OptionalSessionDep` + `owned_conversion` (404 for unknown or another session's). Snapshot item = that conversion. If the record is already finished: snapshot, then `done_of(record)`, then return. Otherwise return right after sending a `done` event.
- Document the `text/event-stream` response with the three event models in the route's `responses`, so `docs/openapi.json` names `SnapshotOut`, `ProgressEventOut` and `DoneEventOut`; the descriptions say upload progress is measured in the browser.

- [ ] **Step 1: Write the failing tests** (TestClient `stream("GET", …)`; parse `event:`/`id:`/`data:` lines with a small helper in the test module; drive the conversion by calling the Lua scripts on the fake Redis):
  - `test_conversion_stream_snapshot_progress_done`: snapshot, then a `PROGRESS` call shows up as `progress`, then `FINISH` → `done`, and the response ends.
  - `test_late_client_gets_done_without_stream_entry` (Review Focus 2): finished conversion, `DEL conv_events`, connect → snapshot then `done`, stream closes.
  - `test_resume_with_last_event_id_has_no_gap_or_duplicate`: read two events, reconnect with the second's id while a third is added → only the third arrives, no snapshot.
  - `test_unknown_last_event_id_gets_snapshot` (Review Focus 4): parametrize `"garbage"`, `"1-0"` (trimmed) → first event is `snapshot`, status 200.
  - `test_other_sessions_conversion_is_404`.
  - `test_session_stream_carries_every_conversion`: two conversions of one session both appear on `/v1/events`, each event names its `conversion_id`; a conversion of another session does not.
  - `test_session_snapshot_lists_recent_finished_conversions`.
- [ ] **Step 2: Run** `uv run pytest api/tests/events/test_events.py -n 0` — expected: FAIL.
- [ ] **Step 3: Implement** repository, service, router; regenerate the OpenAPI schema and frontend types (`make api-types` from the repo root).
- [ ] **Step 4: Run** `uv run pytest` and `uv run ty check` — expected: PASS; `docs/openapi.json` contains `/api/v1/events` and the three models.
- [ ] **Step 5: Commit** `feat(shared): stream conversion progress over sse` (with `docs/openapi.json`, `schema.d.ts`)

### Task 8: nginx, end-to-end, docs

**Files:**
- Modify: `src/nginx/default.conf.template`
- Modify: `src/backend/integration_tests/test_end_to_end.py`
- Modify: `docs/info/redis-keys.md` (§2 `stage`/`step` values, §8 streams built with fields and limits, `batch:{id}:events` still planned; header `Updated` → the day of the change)

nginx location, placed before `location /api/`, with the same `proxy_set_header` lines that block inherits from `server`:

```nginx
location ~ ^/api/v1/(.*/)?events$ {
    proxy_pass http://api;
    proxy_buffering off;
    proxy_cache off;
    proxy_read_timeout 1h;
}
```

- [ ] **Step 1: Extend** `test_upload_convert_poll_download` (or add `test_upload_convert_streams_progress`): open `/api/v1/conversions/{id}/events` after submit, run the worker task, assert the event names are `snapshot`, one or more `progress` with non-decreasing `percent`, a `packaging` stage, then `done` with `status == "succeeded"`.
- [ ] **Step 2: Run** `uv run pytest integration_tests -n 0` — expected: PASS.
- [ ] **Step 3: Edit** the nginx template and `redis-keys.md`; check the nginx config: `docker compose run --rm nginx nginx -t` from the repo root — expected: `syntax is ok`.
- [ ] **Step 4: Manual check** (record the result in the PR): `make up`, upload a large PNG through `http://localhost/api/v1/...`, `curl -N http://localhost/api/v1/conversions/<id>/events -b <cookie>` → events arrive one by one as they happen, not in one burst at the end.
- [ ] **Step 5: Run** `make check` from the repo root — expected: PASS. **Commit** `feat(be): proxy sse through nginx and document the event streams`
