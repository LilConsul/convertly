# Batches from files Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Draft | 2026-12-15 | 2026-12-15 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `POST/GET/DELETE /v1/batches` from uploaded files, with held items released in portions under the
active-conversions limit, combined status and SSE, and a streamed archive of the results.

**Architecture:** A batch is a thin index (`batch:{id}`, `batch:{id}:items`, `batch:{id}:held`) over ordinary
`conv:{id}` records. The API creates every item at once (stage `held`) in one Lua script and releases what fits.
A new scheduler job releases the rest as slots free up, computes the counts from the items, publishes summary
events and sets the final status. Counts are never stored as counters.

**Tech Stack:** Python 3.14, FastAPI, redis-py asyncio, Lua (fakeredis in tests), pytest, uv.

**Spec:** [`docs/superpowers/specs/2026-12-15-batches-design.md`](../specs/2026-12-15-batches-design.md). Zip input
(the unpack task, `unpacking`, `unpack_errors`, `FileRecord.batch`) is plan 2 and is out of scope here.

## Global Constraints

- Follow `src/backend/AGENTS.md`: PEP 695 generics, lazy annotations, `TC` imports, mccabe ≤ 10, `HTTPStatus`
  members, `...HttpError` subclasses only, `Field(examples=...)` on every model field, settings imported as
  `from convertly_core.settings import settings`.
- Lua lives in `.lua` files: shared ones in `core/convertly_core/infra/lua/`, the API's in
  `api/convertly_api/batches/lua/`. Every key a script touches is passed in `KEYS`.
- Key names only from `convertly_core.infra.keys`; hashes only through `convertly_core.infra.records`.
- A Lua script never `unpack`s a list that grows with the item count (Lua's stack limit): per-item data goes in
  `ARGV` as one JSON string per item, decoded with `cjson.decode`.
- New settings: `MAX_BATCH_ITEMS=500`, `MAX_BATCH_BYTES` (default: `SESSION_STORAGE_QUOTA`), in
  `convertly_core.settings` and `.env.example`.
- New error codes: `batch_too_large` (400), `batch_not_finished` (409).
- Every task that changes the API regenerates `docs/openapi.json` and the frontend types (`make api-types`) and
  stages them.
- `docs/info/redis-keys.md` is updated in the task that adds or changes each key.
- Commands run from `src/backend`. Tests: `uv run pytest <path> -n 0`. Before the last commit: `make check` from
  the repo root.
- Commits follow `.gitmessage`: `feat(be): ...`, body with `Refs #51`.

## Review Focus

1. A session that already holds every active slot with single conversions submits a batch: every item is `held`,
   nothing is queued, and items are released one by one as the singles finish (test in Task 5).
2. `DELETE /v1/conversions/{id}` on a held item cancels it; the release skips it and the batch counts it as
   `cancelled` (test in Task 5).
3. `DELETE /v1/files/{id}` on the source of a held item is refused with `409 file_in_use`, because the create
   script pins every source (test in Task 3).
4. The same `(file_id, target, options)` pair twice in one request makes one item, not two (test in Task 3).
5. Two results with the same name, plus one expired result, go into the archive as `a.webp`, `a (2).webp`, and the
   expired one is left out without breaking the stream (test in Task 6).

---

### Task 1: Core records, keys, settings and the `held` stage

**Files:**
- Modify: `core/convertly_core/infra/keys.py`, `core/convertly_core/infra/records.py`,
  `core/convertly_core/settings.py`, `.env.example`, `core/convertly_core/infra/lua/emit_fn.lua`
- Test: `core/tests/infra/test_keys.py`, `core/tests/infra/test_records.py`, `core/tests/infra/test_scripts.py`
  (add to the existing files, or create them under `core/tests/infra/`)

**Interfaces:**
- Produces:
  - `keys.batch(batch_id) -> "batch:{id}"`, `keys.batch_items(batch_id) -> "batch:{id}:items"`,
    `keys.batch_held(batch_id) -> "batch:{id}:held"`, `keys.batch_events(batch_id) -> "batch:{id}:events"`,
    `keys.batches_owner(owner) -> "batches:owner:{owner}"`, `keys.BATCHES_OPEN: Final = "batches:open"`.
  - `ProgressStage.HELD = "held"`.
  - `ConversionRecord.batch: str | None = None`.
  - `class BatchStatus(StrEnum)`: `UNPACKING`, `IN_PROGRESS`, `SUCCEEDED`, `PARTIALLY_SUCCEEDED`, `FAILED`,
    `CANCELLED`, with `.finished` like `ConversionStatus`.
  - `class BatchRecord(_Record)`: `owner: str`, `status: BatchStatus`, `cancel: bool = False`,
    `created_at: int`, `finished_at: int | None = None`, `expires_at: int | None = None`,
    `summary: BatchSummary | None = None`.
  - `class BatchSummary(BaseModel)` (frozen): `total`, `held`, `queued`, `running`, `succeeded`, `failed`,
    `cancelled: int`, `percent: int`.
  - `settings.max_batch_items: int = 500`, `settings.max_batch_bytes: int` (validator: defaults to
    `session_storage_quota` when unset).

- [ ] **Step 1: Write the failing tests**

```python
def test_batch_keys():
    assert keys.batch("b1") == "batch:b1"
    assert keys.batch_items("b1") == "batch:b1:items"
    assert keys.batch_held("b1") == "batch:b1:held"
    assert keys.batch_events("b1") == "batch:b1:events"
    assert keys.batches_owner("o") == "batches:owner:o"
    assert keys.BATCHES_OPEN == "batches:open"

def test_batch_record_round_trips_with_summary():
    summary = BatchSummary(total=3, held=1, queued=1, running=0, succeeded=1, failed=0, cancelled=0, percent=33)
    record = BatchRecord(id="b1", owner="o", status=BatchStatus.IN_PROGRESS, created_at=1, summary=summary)
    assert BatchRecord.from_hash("b1", record.to_hash()) == record

def test_conversion_record_keeps_its_batch():
    ...  # build a minimal ConversionRecord with batch="b1", stage=ProgressStage.HELD; round-trip; assert both kept

def test_max_batch_bytes_defaults_to_the_storage_quota():
    s = Settings(_env_file=None, session_storage_quota=123)
    assert s.max_batch_items == 500
    assert s.max_batch_bytes == 123

def test_emit_tags_events_of_a_batch_item(redis):  # fakeredis, run a tiny script = EMIT_FN + "emit(...)"
    # conv:{id} has batch=b1 -> both stream entries carry batch_id=b1; without the field, no batch_id
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest core/tests/infra -n 0 -k "batch or emit"`
Expected: FAIL (`AttributeError: module ... has no attribute 'batch'`, etc.)

- [ ] **Step 3: Implement**

Add the keys, enums, records and settings above. In `emit_fn.lua`, read `HGET conv_key 'batch'` next to
`expires_at` and, when set, append `'batch_id', <id>` to `fields` before both `XADD`s. Add the two settings to
`.env.example` next to `MAX_ACTIVE_CONVERSIONS` with a one-line comment each.

- [ ] **Step 4: Run the tests**

Run: `uv run pytest core -n 0`
Expected: PASS (the whole core suite: `ProgressStage` and `emit` are used everywhere)

- [ ] **Step 5: Commit**

`feat(be): add batch records, keys and the held stage`

---

### Task 2: Batch summary and the shared release script

**Files:**
- Create: `core/convertly_core/infra/batches.py`, `core/convertly_core/infra/lua/release_held_fn.lua`,
  `core/convertly_core/infra/lua/release_held.lua`
- Modify: `core/convertly_core/infra/scripts.py`
- Test: `core/tests/infra/test_batches.py`

**Interfaces:**
- Consumes: Task 1 records and keys.
- Produces:
  - `summarize(items: Sequence[ConversionRecord | None]) -> BatchSummary` in `infra/batches.py`. A `None` (gone)
    counts as `failed`. `held` = `not_started` with stage `held`; `queued` = other `not_started`; `running` =
    `in_progress`. `percent` = round(mean of item percents), finished = 100, held/queued/no percent = 0; 0 items →
    0.
  - `final_status(summary: BatchSummary) -> BatchStatus | None`: None while `held + queued + running > 0`; else
    all succeeded → `SUCCEEDED`; some → `PARTIALLY_SUCCEEDED`; none and `failed > 0` → `FAILED`; else `CANCELLED`.
  - `RELEASE_HELD: Final` in `scripts.py` = `JOIN_ROTATION_FN + EMIT_FN + RELEASE_HELD_FN + release_held.lua`, and
    `RELEASE_HELD_FN: Final` for embedding in the API's create script.
  - `release_held_args(owner: str, batch_id: str,
    candidates: Sequence[ConversionRecord], active_members: Sequence[str], *, limit: int, session_ttl: str)
    -> tuple[list[str], list[str]]`, a pure builder (core imports no Redis client); callers read the head of `batch:{id}:held`
    (`LRANGE 0 limit-1`) and `convs:active:{owner}` themselves and load the candidates.
- Lua function `release_held(...)` in `release_held_fn.lua`: drops stale active members (same rule as
  `create_conversion.lua`), computes free = limit − `SCARD`, then walks the candidates in order while free > 0:
  a candidate is released only if it is still `LINDEX held 0` (so a concurrent release never doubles it) and
  `status == not_started` with stage `held`; a finished or gone one is just `LPOP`ped. Releasing = `LPOP held`,
  `HSET stage queued`, `SADD active`, `RPUSH pending:{queue}:{owner}`, `join_rotation`, `emit` a
  `progress`/`queued` event. Returns the number released. Keys per candidate: `conv:{id}`, `conv:{id}:events`,
  `pending:{queue}:{owner}` and `pending:{queue}:sessions` of its queue.

- [ ] **Step 1: Write the failing tests**

```python
def test_summarize_counts_and_percent():  # held, queued, running at 40, succeeded, failed, None
    s = summarize([held, queued, running40, succeeded, failed, None])
    assert (s.total, s.held, s.queued, s.running, s.succeeded, s.failed, s.cancelled) == (6, 1, 1, 1, 1, 2, 0)
    assert s.percent == round((0 + 0 + 40 + 100 + 100 + 100) / 6)

@pytest.mark.parametrize(("counts", "status"), [
    ({"succeeded": 2}, BatchStatus.SUCCEEDED),
    ({"succeeded": 1, "cancelled": 1}, BatchStatus.PARTIALLY_SUCCEEDED),
    ({"failed": 1, "cancelled": 1}, BatchStatus.FAILED),
    ({"cancelled": 2}, BatchStatus.CANCELLED),
    ({"succeeded": 1, "held": 1}, None),
])
def test_final_status(counts, status): ...

def test_release_fills_only_free_slots(redis):  # limit 2, 1 active single, 3 held -> 1 released, in order
def test_release_skips_finished_and_gone_candidates(redis):  # head cancelled -> popped, next released
def test_release_never_doubles_an_item(redis):  # run twice with the same stale candidates -> released once
def test_release_emits_queued_with_batch_id(redis):
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest core/tests/infra/test_batches.py -n 0`
Expected: FAIL (`ModuleNotFoundError: convertly_core.infra.batches`)

- [ ] **Step 3: Implement `summarize`, `final_status`, the Lua function and script, and `release_held_args`**

- [ ] **Step 4: Run the tests**

Run: `uv run pytest core -n 0`
Expected: PASS

- [ ] **Step 5: Commit**

`feat(be): add batch summary and the release script`

---

### Task 3: `POST /v1/batches`

**Files:**
- Create: `api/convertly_api/batches/{__init__,router,service,repository,schemas,openapi}.py`,
  `api/convertly_api/batches/lua/create_batch.lua`, `api/convertly_api/common/idempotency.py`
- Modify: `api/convertly_api/router.py`, `api/convertly_api/common/errors.py`,
  `api/convertly_api/conversions/service.py`, `api/convertly_api/conversions/schemas.py`
- Test: `api/tests/batches/test_create.py`

**Interfaces:**
- Consumes: Task 1 records/keys/settings, Task 2 `RELEASE_HELD_FN`, `release_held_args`.
- Produces:
  - `BatchIn` (extra forbid): `file_ids: list[str] | None`, `items: list[BatchItemIn] | None`,
    `targets: list[str] | None`, `options: dict[str, JsonValue] | None`; model validator: exactly one of
    `file_ids`, `items` (`archive_file_id` arrives in plan 2); `file_ids` needs `targets`. `BatchItemIn`:
    `file_id: str`, `targets: list[str] | None`, `options: dict[str, JsonValue] | None`.
  - `BatchOut`: `id`, `status: BatchStatus`, `counts: BatchCountsOut`, `percent: int`, `created_at`,
    `finished_at`, `expires_at` (datetimes like `ConversionOut`), `archive: str | None` (href), `items:
    Page[ConversionOut]`. `BatchOut.of(record, summary, items_window, url)`. `batch_href(id)`,
    `BATCHES_HREF`.
  - `ConversionOut.batch_id: str | None`; `StageOut.HELD`; `ProgressOut.of` maps stage `held`.
  - `BatchTooLargeHttpError` (400, `batch_too_large`), `BatchNotFinishedHttpError` (409, `batch_not_finished`).
  - In `conversions/service.py`: extract `async def plan_item(redis, source: FileRecord, target: str, options:
    dict[str, JsonValue], *, owner: str, now: int, capable: Capabilities, batch: str | None = None,
    item_path: str = "") -> PlannedItem`, where `PlannedItem` is a frozen dataclass `(record: ConversionRecord,
    reused: bool)`: either a new record (stage `queued` for `_create`, the caller sets `held` for a batch) or the
    reusable earlier one. Errors carry `target` prefixed with `item_path` (e.g. `items[3].options.quality`).
    `_create` uses it.
  - `common/idempotency.py`: `async def with_idempotency[T](redis, owner, key: str | None, body: BaseModel,
    create: Callable[[], Awaitable[T]], load: Callable[[str], Awaitable[T | None]], ident: Callable[[T], str])
    -> T`, the loop now in `conversions.service.submit`; conversions and batches both use it. Batch keys use
    `keys.idem(owner, f"batch:{key}")` so they never collide with a conversion's.
  - `batches.service.create(redis, body: BatchIn, *, owner: str, idempotency_key: str | None) -> BatchRecord`.
  - `batches.repository.create_batch(redis, batch: BatchRecord, items: list[ConversionRecord], reused: list[str],
    order: list[str], *, now: int, limit: int) -> CreateBatchOutcome` (`CREATED = 1`, `SOURCE_GONE = 0`).
- `create_batch.lua` (embeds `JOIN_ROTATION_FN`, `EMIT_FN`, `RELEASE_HELD_FN`): checks every source file is the
  owner's and unexpired (else 0, nothing written); writes `batch:{id}`; for each new item `HSET conv:{id}`
  (decoded from its JSON), `SADD file:{src}:pins`, `ZADD convs:owner`, emits `progress`/`held`; `RPUSH`
  `batch:{id}:items` in request order (reused ids included) and `batch:{id}:held` (new items only); `SADD
  batches:open`, `ZADD batches:owner:{owner}`; then `release_held` with the first `limit` new items as
  candidates. Returns 1.

- [ ] **Step 1: Write the failing tests**

```python
def test_create_answers_202_with_location(client, uploaded_many):
    r = client.post("/api/v1/batches", json={"file_ids": uploaded_many(3), "targets": ["jpg"]}, headers=CSRF)
    assert r.status_code == HTTPStatus.ACCEPTED
    assert r.headers["Location"] == f"/api/v1/batches/{r.json()['id']}"
    assert r.json()["status"] == "in_progress" and r.json()["counts"]["total"] == 3

def test_items_beyond_free_slots_are_held(client, uploaded_many, use_settings):  # limit 2, 5 files
    body = client.post(...).json()
    assert body["counts"] == {"total": 5, "held": 3, "queued": 2, "running": 0, "succeeded": 0, "failed": 0, "cancelled": 0}

def test_targets_times_files_make_items(client, uploaded_many):  # 2 files x ["jpg","webp"] -> total 4
def test_item_overrides_replace_the_defaults(client, uploaded_many):  # items[1].options used, not top-level
def test_duplicate_pairs_make_one_item(client, uploaded_many):  # same file_id twice -> total 1
def test_invalid_item_is_400_naming_it_and_stores_nothing(client, uploaded_many, redis):
    # items[1].options.quality = 999 -> 400, target.name == "items[1].options.quality", no batch:* keys
def test_too_many_items_is_batch_too_large(client, uploaded_many, use_settings):  # max_batch_items=2, 3 files
def test_too_many_bytes_is_batch_too_large(client, uploaded_many, use_settings):
def test_another_sessions_file_is_404(...):
def test_exactly_one_of_file_ids_or_items(client):  # both, or neither -> 400
def test_reused_conversion_counts_as_succeeded(client, uploaded, finished_conversion):
def test_held_source_cannot_be_deleted(client, uploaded_many, use_settings):  # DELETE /files/{src} -> 409 file_in_use
def test_idempotent_retry_returns_the_same_batch(client, uploaded_many):
def test_several_targets_on_conversions_point_to_batches(client, uploaded):
    assert "POST /api/v1/batches" in client.post(... targets=["jpg","webp"]).json()["errors"][0]["message"]
```

`uploaded_many(n)` is a new fixture in `api/tests/batches/conftest.py` that uploads `n` distinct PNGs (vary one
pixel per file so their hashes differ) with `make_png`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest api/tests/batches/test_create.py -n 0`
Expected: FAIL (404 on `/api/v1/batches`)

- [ ] **Step 3: Implement**

Order in `service.create`: size checks (item count, then summed source sizes) before any Redis write; load each
distinct source once; `plan_item` per pair; dedupe pairs by `(file_id, target, canonical options JSON)`;
`create_batch`. The `BatchNotSupportedHttpError` message becomes `"Only one target per conversion; for several,
use POST /api/v1/batches."`. Register the router; `POST` answers `202`, `Location`, `Retry-After: 1`.

- [ ] **Step 4: Run the tests, then the whole API suite, then regenerate the contract**

Run: `uv run pytest api -n 0`, then `make api-types` from the repo root.
Expected: PASS; `docs/openapi.json` and `schema.d.ts` changed.

- [ ] **Step 5: Update `redis-keys.md` (§3 diagram, §6 rows for `batch:{id}`, `batch:{id}:items`, `batch:{id}:held`, `batches:open`, `batches:owner:{owner}`, the `batch` and `held` notes on `conv:{id}`), then commit**

`feat(be): add POST /v1/batches`

---

### Task 4: Reading batches

**Files:**
- Modify: `api/convertly_api/batches/{router,service,repository,schemas}.py`
- Test: `api/tests/batches/test_read.py`

**Interfaces:**
- Consumes: Task 3 schemas, Task 2 `summarize`.
- Produces: `GET /v1/batches/{id}` → `BatchOut` (first page of items, `limit` 50); `GET /v1/batches/{id}/items`
  → `Page[ConversionOut]` (`PageQuery`); `GET /v1/batches` → `Page[BatchOut]` without `items` pages (use a
  `BatchSummaryOut` = `BatchOut` minus `items`). `batches.service.owned_batch(redis, id, session) ->
  BatchRecord` (`404` for none/another session). Item pages use `window_of` with `Cursor(score=-index, id)` so
  list order is kept.

- [ ] **Step 1: Write the failing tests**

```python
def test_get_batch_reports_counts_from_the_items(client, batch_of_three, redis):  # mark one item succeeded in redis
def test_item_pages_keep_request_order(client, batch_of_three):  # limit=2 -> 2 items + next; next page -> 1
def test_gone_item_counts_as_failed(client, batch_of_three, redis):  # delete one conv:{id}
def test_list_batches_newest_first(client, uploaded_many):
def test_another_sessions_batch_is_404(...):
def test_archive_href_only_once_final_with_a_success(client, batch_of_three, redis):
```

- [ ] **Step 2: Run them to see them fail** — `uv run pytest api/tests/batches/test_read.py -n 0`, Expected: FAIL (404/405)

- [ ] **Step 3: Implement the three routes**

- [ ] **Step 4: Run** — `uv run pytest api -n 0` PASS; `make api-types`

- [ ] **Step 5: Commit** — `feat(be): read batches and their items`

---

### Task 5: Scheduler `batches` job

**Files:**
- Create: `scheduler/convertly_scheduler/batches.py`, `scheduler/convertly_scheduler/lua/finish_batch.lua`
- Modify: `scheduler/convertly_scheduler/main.py`, `scheduler/convertly_scheduler/queue_timeout.py`
- Test: `scheduler/tests/test_batches.py`, `scheduler/tests/test_queue_timeout.py`

**Interfaces:**
- Consumes: Task 2 `summarize`, `final_status`, `RELEASE_HELD`, `release_held_args`; Task 1 keys and records.
- Produces:
  - `async def tick_batches(redis: Redis, *, now: int) -> None`: for each member of `batches:open`, in its own
    `try` (one bad batch never stops the others; log with `logger.exception`): `release`, then `publish`, then
    `finish`.
  - `async def release(redis, batch: BatchRecord) -> int` (reads held head and active members, runs
    `RELEASE_HELD`).
  - `async def publish(redis, batch: BatchRecord, summary: BatchSummary) -> bool`: when `summary != batch.summary`,
    `HSET summary` and `XADD` a `batch` entry (`event=batch`, `batch_id`, `summary` JSON) to `batch:{id}:events`
    and `session:{owner}:events` (`MAXLEN ~ EVENTS_MAXLEN`; session stream `PEXPIRE` session TTL). One small Lua
    script or a `MULTI` pipeline — the builder's call, since it touches one batch's keys only.
  - `finish_batch.lua`: if `status` is still open, set `status`, `finished_at`, `expires_at` (ARGV: the latest
    item `expires_at`, or now + `FILE_TTL` when none), `PEXPIREAT` `batch:{id}`, `:items`, `:events`, `DEL
    :held`, `SREM batches:open`, `ZADD`-keep and `PEXPIREAT GT` `batches:owner:{owner}`, `XADD` `done` to the
    batch stream and `batch_done` to the session stream (`batch_id`, `status`). Idempotent.
  - `main.batches_job(redis) -> loop.Periodic("batches", settings.scheduler_tick_seconds, ...)`, added to the
    job list.
  - `queue_timeout.fail_held_too_long(redis, *, now) -> int`: for open batches created `queue_timeout_seconds`
    ago or more, fail each held item (`FINISH`-like: status `failed`, code `timeout`, unpinned, `LREM` from held)
    — reuse `dispatcher.fail_waiting` if its keys fit a held item, else a small `fail_held.lua`. Called from
    `cleanup_job` after `fail_waiting_too_long`.

- [ ] **Step 1: Write the failing tests**

```python
async def test_held_items_are_released_as_singles_finish(redis, settings):  # Review Focus 1
    # limit 2; two single conversions active; batch of 3 all held
    await tick_batches(redis, now=NOW); assert counts(redis, bid).held == 3
    finish_single(redis, 0); await tick_batches(redis, now=NOW); assert counts(redis, bid).held == 2

async def test_cancelled_held_item_is_skipped_and_counted(redis):  # Review Focus 2: CANCEL on a held item
async def test_summary_is_published_only_when_it_changes(redis):  # two ticks, no change -> one batch event
async def test_batch_finishes_once_with_done_and_batch_done(redis):  # stream entries, SREM open, TTL set
async def test_finished_batch_expires_with_its_latest_item(redis):
async def test_one_broken_batch_does_not_stop_the_others(redis, caplog):  # malformed batch hash
async def test_held_items_time_out(redis, settings):  # in test_queue_timeout.py
```

- [ ] **Step 2: Run them to see them fail** — `uv run pytest scheduler -n 0 -k batch`, Expected: FAIL (ImportError)

- [ ] **Step 3: Implement** the module, script, job registration and timeout

- [ ] **Step 4: Run** — `uv run pytest scheduler -n 0`, Expected: PASS

- [ ] **Step 5: Update `redis-keys.md` (§8 `batch:{id}:events` built, writer = scheduler; the `batch`/`batch_done` session entries; §6 who writes the final status; the queue-timeout paragraph), then commit**

`feat(be): release held batch items and finish batches in the scheduler`

---

### Task 6: Archive download

**Files:**
- Create: `api/convertly_api/batches/archive.py`
- Modify: `api/convertly_api/batches/{router,openapi}.py`
- Test: `api/tests/batches/test_archive.py`

**Interfaces:**
- Consumes: Task 4 `owned_batch`, `files.repository.get_file`, `StorageDep`.
- Produces: `GET /v1/batches/{id}/archive` → `StreamingResponse` (`application/zip`,
  `Content-Disposition: attachment; filename="<id>.zip"`, no `ETag`, no `Accept-Ranges`). `409
  batch_not_finished` before final; `404` with no succeeded item. `archive.unique_names(names: Iterable[str]) ->
  list[str]` (` (2)`, ` (3)` before the extension, case-insensitive clash check).
  `archive.stream_zip(entries: list[tuple[str, Path]]) -> AsyncIterator[bytes]`: stdlib `zipfile` in `ZIP_STORED`
  mode over a write-only buffer, each file read in chunks in `asyncio.to_thread`; ZIP64 on. A result whose file
  record or blob is gone at read time is skipped (logged with its file id). The openapi module documents the
  response and that it has no `ETag`/`Range` (the stated exception to #46).

- [ ] **Step 1: Write the failing tests**

```python
def test_unique_names():
    assert unique_names(["a.webp", "A.webp", "a.webp", "b"]) == ["a.webp", "A (2).webp", "a (3).webp", "b"]

def test_archive_holds_every_success(client, finished_batch):  # zipfile.ZipFile(BytesIO(r.content)).namelist()
def test_clashing_and_expired_results(client, finished_batch_with_clash_and_expired):  # Review Focus 5
def test_archive_has_no_etag_or_ranges(client, finished_batch):
def test_archive_before_final_is_409(client, batch_of_three):
def test_archive_without_success_is_404(client, failed_batch):
```

- [ ] **Step 2: Run them to see them fail** — `uv run pytest api/tests/batches/test_archive.py -n 0`

- [ ] **Step 3: Implement**

- [ ] **Step 4: Run** — `uv run pytest api -n 0` PASS; `make api-types`

- [ ] **Step 5: Commit** — `feat(be): stream a batch's results as one zip`

---

### Task 7: Batch events over SSE

**Files:**
- Modify: `api/convertly_api/events/{schemas,service,router}.py`
- Test: `api/tests/events/test_batch_events.py`, `api/tests/events/test_schemas.py`

**Interfaces:**
- Consumes: Task 5 stream entries (`event=batch` with `summary` JSON, `event=done` / `batch_done` with
  `status`), Task 4 `owned_batch`, Task 3 `BatchOut`.
- Produces:
  - `ProgressEventOut.batch_id` and `DoneEventOut.batch_id` (`str | None`), read from the entry's `batch_id`.
  - `BatchEventOut`: `batch_id`, `status: BatchStatus`, `counts: BatchCountsOut`, `percent`. `BatchDoneEventOut`:
    `batch_id`, `status`.
  - `event_of` learns `batch` and `batch_done`; on the batch stream, `done` maps to `BatchDoneEventOut`
    (`event_of(fields, *, stream: Literal["session", "conversion", "batch"])`). `EventOut`'s union and its
    docstring list the new events.
  - `GET /v1/batches/{id}/events` (in `events/router.py`, like `conversion_events`): snapshot = `BatchEventOut`
    of the current state, then `batch` events, then `done`, then closes; a batch already final gets `done` from
    its record (same shape as `conversion_events`).

- [ ] **Step 1: Write the failing tests**

```python
def test_batch_stream_snapshot_then_done(client, batch_of_three, redis):  # finish items + tick -> events end with done
def test_finished_batch_gets_done_at_once(client, finished_batch):
def test_session_stream_carries_batch_and_batch_done(client, batch_of_three, redis):
def test_item_events_carry_batch_id(client, batch_of_three, redis):
def test_event_of_batch_entries():  # schemas unit test
```

- [ ] **Step 2: Run them to see them fail** — `uv run pytest api/tests/events -n 0 -k batch`

- [ ] **Step 3: Implement**

- [ ] **Step 4: Run** — `uv run pytest api -n 0` PASS; `make api-types`

- [ ] **Step 5: Commit** — `feat(be): stream batch progress over SSE`

---

### Task 8: `DELETE /v1/batches/{id}`, limits and docs

**Files:**
- Create: `api/convertly_api/batches/lua/cancel_held.lua`
- Modify: `api/convertly_api/batches/{router,service,repository}.py`, `api/convertly_api/system/schemas.py`,
  `api/convertly_api/system/router.py` (or service), `docs/info/browser-flow.md`, `docs/info/redis-keys.md`,
  `src/backend/AGENTS.md` (the `batches/` domain in the FastAPI layout list)
- Test: `api/tests/batches/test_cancel.py`, `api/tests/test_foundation.py` (limits)

**Interfaces:**
- Consumes: Task 4 `owned_batch`, `conversions.repository.cancel_conversion`, Task 2 `summarize`.
- Produces:
  - `batches.service.cancel(redis, id, session) -> tuple[BatchRecord, BatchSummary, bool]` (bool: items still
    running). `HSET cancel 1`; `cancel_held.lua` cancels every id left in `batch:{id}:held` (status `cancelled`,
    `finished_at`, `expires_at` = now + `FILE_TTL`, unpinned, `PEXPIREAT`, `keep_listed`, `done`/`cancelled`
    event, `DEL held`) — reads the held list first and passes each id's keys; then `CANCEL` on each queued or
    running item. `200` when nothing runs any more, `202` + `Retry-After: 1` otherwise. The scheduler's next tick
    sets the final status.
  - `LimitsOut.max_batch_items`, `LimitsOut.max_batch_bytes`.

- [ ] **Step 1: Write the failing tests**

```python
def test_delete_cancels_held_and_queued_items(client, batch_of_five_with_three_held, redis):
def test_delete_with_a_running_item_is_202(client, batch_of_three, redis):  # one item in_progress
def test_delete_keeps_succeeded_results(client, batch_of_three, redis):
def test_delete_of_a_finished_batch_is_200_and_changes_nothing(client, finished_batch):
def test_limits_report_batch_limits(client):
```

- [ ] **Step 2: Run them to see them fail** — `uv run pytest api/tests/batches/test_cancel.py api/tests/test_foundation.py -n 0`

- [ ] **Step 3: Implement**, then the docs: `browser-flow.md` (one paragraph: several files go through
  `POST /batches`; the `batch_not_supported` pointer), `redis-keys.md` (the built list in the note at the top,
  `cancel` on `batch:{id}`), `AGENTS.md` (`batches/` in the domain list).

- [ ] **Step 4: Run everything** — `make check` from the repo root. Expected: all green, `docs-check` included.

- [ ] **Step 5: Commit** — `feat(be): cancel batches and report batch limits`
