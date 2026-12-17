# Batches: zip input (plan 2) Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-15 | 2026-12-17 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `POST /v1/batches` with `archive_file_id`: a worker unpacks the uploaded zip safely (no zip-slip, no
zip bomb) into ordinary uploads and turns them into the batch's items, which then run exactly like plan 1's.

**Architecture:** (as first planned; the scheduler kicks the task instead, see decision 7) The API stores the batch as `unpacking`, pins the zip and kicks `convertly.unpack` straight
onto `queue:fast`. The fast worker checks the zip with a pure core module (`convertly_core.engine.zip_input`),
streams each entry into storage as a `file:{id}` (quota-checked), plans the pairs with core's batch rules and
creates the items with the same `create_batch.lua` the API uses, moved into core. A batch that cannot unpack
ends through one core script, `end_unpack.lua`, used by the worker (failure), the API (`DELETE`) and the
scheduler (timeout).

**Tech Stack:** Python 3.14, `zipfile`, FastAPI, taskiq + taskiq-redis (`RedisStreamBroker`), Redis Lua,
fakeredis and pytest.

**Spec:** [`docs/superpowers/specs/2026-12-15-batches-design.md`](../specs/2026-12-15-batches-design.md),
sections "Creating a batch" (zip input and the builder-check call), "Unpacking a zip (worker)", "Releasing held
items", "Cancel", "Errors", "Settings and limits". Plan 1:
[batches from files](2026-12-15-batches-from-files.md).

## Branch and PR

Stacked on PR [#121](https://github.com/LilConsul/convertly/pull/121): branch `yehor/batches-zip` from
`yehor/batches-spec`, PR base `yehor/batches-spec`. When #121 merges and its branch is deleted, GitHub
retargets this PR to `master`. Changes pushed to #121 afterwards come in by merging `yehor/batches-spec` into
`yehor/batches-zip` (no rebase of a pushed branch).

## Global Constraints

- Settings: `MAX_ZIP_UNCOMPRESSED_SIZE` (default: `SESSION_STORAGE_QUOTA`), `MAX_ZIP_RATIO` (default `100`), both in
  `convertly_core.settings` **and** `.env.example`, both in `GET /v1/limits` as `max_zip_uncompressed_size` and
  `max_zip_ratio`.
- `MAX_BATCH_ITEMS` caps usable entries × targets (items, not entries).
- Task name `convertly.unpack`, kicked onto `queue:fast` only. Not counted against `MAX_ACTIVE_CONVERSIONS`, never
  on `pending:`, `convs:active`, `convs:running`; no synthetic `conv:{id}`.
- Batch-level codes: `zip_unsafe`, `zip_too_large`, `timeout` (existing), stored on the batch (not HTTP errors).
  Per-entry codes in `unpack_errors`: `skipped`, `unsupported`, `invalid_field`, `storage_quota_exceeded` (plus
  `unknown_format` and `missing_tool` from core's `Skipped`/`Failed`, see the decisions).
- Extracted entries: `file:{id}`, kind `upload`, name = the entry's path in the zip (`photos/a.png`), new field
  `batch`, expire after `FILE_TTL_SECONDS`, count against the storage quota, listed in `GET /v1/files`.
- Archive names keep the zip's folders and number clashes with core's `number_clashes` (`a.webp`, `a-1.webp`).
- Every Redis key a script touches goes in `KEYS`. No change to the CLI.
- API contract files (`docs/openapi.json`, `src/frontend/src/lib/api/schema.d.ts`) are regenerated with
  `make api-types`, never edited by hand.
- Commits: `feat(be): ...` / `feat(shared): ...` (contract changes), at most 72 chars, `Refs #51`.
- Tests run with `uv --directory src/backend run pytest <path>`; `make check` before the PR.

## Decisions this plan takes (the spec leaves them to the builder or is silent)

1. **Module names.** Zip safety: `convertly_core/engine/zip_input.py` (pure, no Redis, so the CLI can reuse it).
   Item building: `convertly_core/infra/items.py`. `create_batch.lua` moves to `convertly_core/infra/lua/`.
2. **Pairs skipped by core rules go into `skipped`, as in file batches.** A same-format or unsupported (entry,
   target) pair becomes a `SkippedPair` with the extracted file's id, exactly as plan 1 does; `unpack_errors` holds
   what is about an *entry* (symlink, directory, encrypted, unknown format, quota hit, missing tool), each
   `{entry, target?, code, message}`. This follows the core-reuse rework: one vocabulary (`Skipped`/`Failed`
   codes) for both inputs.
3. **An option no converter has, or a value every converter rejects,** cannot be a `400` (the worker finds the
   formats), so it fails the batch with `invalid_options` and core's message.
4. **The batch gets a batch-level `error`** (`StoredError`: `code`, `message`) for `zip_unsafe`, `zip_too_large`,
   `invalid_input` (not a zip, corrupt), `invalid_options`, `unsupported` (nothing usable), `timeout`,
   `service_unavailable` (kick failed). `BatchOut.error` shows it. The spec says "stored on the batch" without a
   field name.
5. **Ratio check only for entries of 1 MiB or more** (`RATIO_MIN_SIZE = 1 << 20`). A 2 KB blank BMP or text file
   compresses past 100× and is no bomb; the declared-total limit and real-byte counting still cap every entry.
   The spec section is updated to say so.
6. **Extracted file ids are derived:** `entry_file_id(batch_id, index) = uuid5(NAMESPACE_URL,
   f"convertly:{batch_id}:{index}").hex`, and the batch stores `extracted` (the number of entries taken), so
   `DELETE` finds them without a new key.
7. **The API kicks with its own kick-only `RedisStreamBroker`** on `queue:fast`, started in the lifespan. A failed
   kick ends the batch `failed` / `service_unavailable` and answers `503`.
   *Superseded after review:* the API only stores the batch `unpacking`; the scheduler's `batches` job kicks
   `convertly.unpack` once (`batch:{id}.kicked_at`) and retries a failed send on its next tick. No broker in the
   API, no `503` on this path (see the spec, "Creating a batch").
8. **No reuse lookup in the worker.** Extracted entries are new uploads; `reuse:` would rarely hit and would need
   the API's lookup in core. Items still get their `reuse_key`, so later conversions can reuse them.

## Review Focus

1. **Small, highly compressible entries** (a blank image, a text file) must not be called a bomb: covered by the
   `RATIO_MIN_SIZE` test in Task 2.
2. **Not a zip, or a truncated/corrupt zip** with format `zip` must end the batch `failed` / `invalid_input`, not
   crash the task into an endless redelivery loop: test in Task 7.
3. **Encrypted entries** must be reported `skipped` (`encrypted`), never block or raise on a password: test in
   Task 2.
4. **A crash halfway through extraction, then redelivery**, must not duplicate files or charge the quota twice:
   test in Task 7.
5. **`DELETE` while still `unpacking`** must end `cancelled`, and the worker that finishes later must release the
   files it extracted: tests in Tasks 6 and 7.

---

### Task 1: Settings, records and core errors

**Files:**
- Modify: `src/backend/core/convertly_core/settings.py`, `.env.example`
- Modify: `src/backend/core/convertly_core/infra/records.py`
- Modify: `src/backend/core/convertly_core/errors.py`
- Modify: `src/backend/core/convertly_core/engine/jobs.py`
- Test: `src/backend/core/tests/test_settings.py`, `src/backend/core/tests/infra/test_records.py`,
  `src/backend/core/tests/engine/test_jobs.py`

**Interfaces:**
- Produces:
  - `Settings.max_zip_uncompressed_size: int | None` (`gt=0`, default None), `Settings.max_zip_ratio: int`
    (`gt=0`, default 100), property `Settings.zip_uncompressed_limit -> int` (the setting, else
    `session_storage_quota`), mirroring `batch_bytes_limit`.
  - `FileRecord.batch: str | None = None`.
  - `class UnpackError(TypedDict)`: `entry: str`, `target: NotRequired[str]`, `code: str`, `message: str`.
  - `BatchRecord` gains `source_archive: str | None = None`, `targets: list[str] = []`,
    `options: dict[str, JsonValue] = {}`, `unpack_errors: list[UnpackError] = []`,
    `error: StoredError | None = None`, `extracted: int = 0`; the JSON validator covers the new list/dict fields.
  - `ZipUnsafeError(ConvertlyError)` with `code = "zip_unsafe"`, `ZipTooLargeError(ConvertlyError)` with
    `code = "zip_too_large"`; add them to whatever code→status/exit maps a test requires every code in.
  - `UNPACK_TASK: Final = "convertly.unpack"` and `class UnpackJob(BaseModel)` (frozen, `extra="forbid"`):
    `schema_version: Literal[1] = 1`, `batch_id: str` (min length 1), `request_id: str | None = None`.

- [ ] **Step 1: Write the failing tests**
  - `test_zip_uncompressed_limit_defaults_to_the_storage_quota`: `Settings(_env_file=None,
    session_storage_quota=10).zip_uncompressed_limit == 10`; with `max_zip_uncompressed_size=5` it is `5`;
    `Settings(_env_file=None).max_zip_ratio == 100`.
  - `test_batch_record_round_trips_zip_fields`: a `BatchRecord` with `source_archive="z1"`, `targets=["webp"]`,
    `options={"quality": 80}`, `unpack_errors=[{"entry": "a/b.txt", "target": "webp", "code": "unsupported",
    "message": "m"}]`, `error={"code": "zip_unsafe", "message": "m"}`, `extracted=3` equals
    `BatchRecord.from_hash(id, record.to_hash())`.
  - `test_file_record_batch_is_optional`: an old hash without `batch` decodes with `batch is None`.
  - `test_unpack_job_rejects_unknown_fields`: `UnpackJob.model_validate({"batch_id": "b", "x": 1})` raises.
- [ ] **Step 2: Run them, expect FAIL** (`AttributeError`/`ValidationError`):
  `uv --directory src/backend run pytest core/tests/test_settings.py core/tests/infra/test_records.py core/tests/engine/test_jobs.py -q`
- [ ] **Step 3: Implement the fields, errors and `UnpackJob` above;** add both settings, commented, to `.env.example`
  next to `MAX_BATCH_BYTES`.
- [ ] **Step 4: Run the same command, expect PASS,** then `uv --directory src/backend run pytest core/tests -q`.
- [ ] **Step 5: Commit** `feat(be): add zip batch settings, records and errors`.

### Task 2: Zip safety module

**Files:**
- Create: `src/backend/core/convertly_core/engine/zip_input.py`
- Create: `src/backend/core/tests/engine/zips.py` (fixture builders), `src/backend/core/tests/engine/test_zip_input.py`

**Interfaces:**
- Consumes: `ZipUnsafeError`, `ZipTooLargeError`, `InvalidInputError` (Task 1).
- Produces:
  ```python
  RATIO_MIN_SIZE: Final = 1 << 20
  JUNK_NAMES: Final = frozenset({".DS_Store", "Thumbs.db"})   # plus any path part "__MACOSX"

  @dataclass(frozen=True, slots=True)
  class ZipEntry:
      index: int          # position in the zip's infolist, stable across redeliveries
      path: str           # normalized POSIX path, e.g. "photos/a.png"
      size: int           # declared uncompressed size
      info: zipfile.ZipInfo

  @dataclass(frozen=True, slots=True)
  class ZipListing:
      entries: list[ZipEntry]                 # usable, in zip order
      skipped: list[tuple[str, str, str]]     # (path, code "skipped", message), reported
      # junk is dropped silently and appears in neither list

  def list_entries(zf: zipfile.ZipFile, *, targets: int, max_items: int,
                   max_total: int, max_ratio: int) -> ZipListing
  def extract_entry(zf: zipfile.ZipFile, entry: ZipEntry, dest: Path, *, budget: int) -> int
  ```
  `list_entries` raises `ZipUnsafeError` (any path rule, fatal), `ZipTooLargeError` (len(entries) × targets >
  max_items, declared total > max_total, an entry ≥ `RATIO_MIN_SIZE` with `file_size > max_ratio *
  max(compress_size, 1)`). `extract_entry` streams in 64 KiB chunks, returns bytes written, raises
  `ZipTooLargeError` as soon as the count passes `entry.size` or `budget` (lying header) and removes `dest` then.
  `zipfile.BadZipFile` / CRC errors become `InvalidInputError`.

Path rules (all on the raw `ZipInfo.filename`): contains `\`; starts with `/`; first part matches
`^[A-Za-z]:`; any part is `..`; contains NUL. Skipped and reported: a directory (name ends with `/`), a symlink
(`(external_attr >> 16) & 0o170000 == 0o120000`), an encrypted entry (`flag_bits & 0x1`).

- [ ] **Step 1: Write the fixture builders** in `zips.py`: `make_zip(entries: list[tuple[str, bytes]]) -> bytes`,
  `symlink_zip()`, `encrypted_flag_zip()` (sets `flag_bits |= 1` on a stored entry), `lying_size_zip()` (an entry
  whose central-directory `file_size` is patched below its real size), `ratio_bomb_zip(size=8 << 20)` (zeros,
  deflated).
- [ ] **Step 2: Write the failing tests** (`targets=1, max_items=500, max_total=1 << 30, max_ratio=100` unless
  said):
  - `test_zip_slip_paths_are_unsafe` parametrized over `"../x.png"`, `"/etc/x"`, `"C:/x.png"`, `"a\\..\\x"`,
    `"a/../../x"`: `pytest.raises(ZipUnsafeError)`.
  - `test_directories_symlinks_and_encrypted_are_skipped`: listing has the one plain file in `entries` and three
    `skipped` rows with messages naming the reason.
  - `test_junk_is_dropped_silently`: `__MACOSX/._a.png`, `.DS_Store`, `x/Thumbs.db` appear nowhere.
  - `test_ratio_bomb_is_too_large`: `ratio_bomb_zip()` raises `ZipTooLargeError`.
  - `test_small_compressible_entry_is_not_a_bomb`: 100 KB of zeros lists fine.
  - `test_entries_times_targets_over_max_items_is_too_large`: 3 entries, `targets=2`, `max_items=5` raises.
  - `test_declared_total_over_limit_is_too_large`: two 10-byte entries, `max_total=15` raises.
  - `test_lying_header_aborts_extraction`: `extract_entry` on `lying_size_zip()` raises `ZipTooLargeError`
    and `dest` does not exist afterwards.
  - `test_extract_writes_the_bytes`: returns the length, `dest.read_bytes()` matches.
  - `test_corrupt_zip_is_invalid_input`: truncated bytes opened through `open_zip(path)` raise
    `InvalidInputError` (add `open_zip(path: Path) -> zipfile.ZipFile` as the one entry point that maps
    `BadZipFile`).
- [ ] **Step 3: Run, expect FAIL** (`ModuleNotFoundError`):
  `uv --directory src/backend run pytest core/tests/engine/test_zip_input.py -q`
- [ ] **Step 4: Implement `zip_input.py`.**
- [ ] **Step 5: Run, expect PASS.**
- [ ] **Step 6: Commit** `feat(be): add zip input safety checks to core`.

### Task 3: Item building in core

**Files:**
- Create: `src/backend/core/convertly_core/infra/items.py`
- Modify: `src/backend/api/convertly_api/conversions/service.py`, `src/backend/api/convertly_api/system/repository.py`
- Test: `src/backend/core/tests/infra/test_items.py` (moved queue-choice tests from the API, if any exist there)

**Interfaces:**
- Produces (moved from the API, behaviour unchanged):
  ```python
  type Capabilities = dict[str, set[str] | None]
  async def worker_converters(redis: Redis) -> Capabilities
  def choose_queue(checked: CheckedConversion, size: int, capable: Capabilities) -> str  # raises MissingToolError
  def build_item(source: FileRecord, checked: CheckedConversion, options: dict[str, JsonValue], *,
                 owner: str, now: int, capable: Capabilities, request_id: str | None,
                 batch: str | None = None) -> ConversionRecord
  def entry_file_id(batch_id: str, index: int) -> str
  ```
  `build_item` sets `reuse_key` with `reuse_key(..., version=__version__)` as `plan_item` does today, stage
  `HELD` when `batch` is given, else `QUEUED`. The API keeps `plan_item` (it adds the reuse lookup) and maps
  `MissingToolError` to `MissingToolHttpError`; `system.repository` re-exports `Capabilities` and
  `worker_converters` or imports them from core.
- [ ] **Step 1: Write the failing tests:** `test_choose_queue_prefers_a_queue_listing_the_converter`,
  `test_choose_queue_falls_back_to_unknown_queue`, `test_choose_queue_raises_missing_tool` (same cases as the API's
  `_queue` docstring), `test_build_item_for_a_batch_is_held` (`stage is ProgressStage.HELD`, `batch == "b"`),
  `test_entry_file_id_is_stable_and_distinct` (same args → same 32-hex id; index 0 ≠ 1).
- [ ] **Step 2: Run, expect FAIL:** `uv --directory src/backend run pytest core/tests/infra/test_items.py -q`
- [ ] **Step 3: Move the code; `plan_item` calls `build_item`.**
- [ ] **Step 4: Run the new tests and the API conversion and batch tests, expect PASS:**
  `uv --directory src/backend run pytest core/tests/infra/test_items.py api/tests -q`
- [ ] **Step 5: Commit** `refactor(be): move item building and queue choice into core`.

### Task 4: Batch scripts in core

**Files:**
- Move: `src/backend/api/convertly_api/batches/lua/create_batch.lua` → `src/backend/core/convertly_core/infra/lua/create_batch.lua`
- Create: `src/backend/core/convertly_core/infra/lua/end_unpack.lua`, `src/backend/core/convertly_core/infra/lua/take_upload.lua`
- Modify: `src/backend/core/convertly_core/infra/scripts.py`, `src/backend/api/convertly_api/batches/repository.py`
- Test: `src/backend/core/tests/infra/test_scripts.py`

**Interfaces:**
- Produces in `convertly_core.infra.scripts`:
  - `CREATE_BATCH` (= `JOIN_ROTATION_FN + EMIT_FN + RELEASE_HELD_FN + create_batch.lua`) and
    `create_batch_args(batch, items, order, members, *, now, limit, expect: str = "") -> tuple[list[str], list[str]]`:
    today's key/argv layout from `repository.create_batch`, plus `expect` appended as the last ARGV. With
    `expect="unpacking"` the script returns `2` and writes nothing unless `batch:{id}.status == "unpacking"`.
  - `class CreateBatchOutcome(IntEnum)`: `SOURCE_GONE = 0`, `CREATED = 1`, `NOT_UNPACKING = 2` (moved from the API).
  - `END_UNPACK` and `end_unpack_args(batch: BatchRecord, status: BatchStatus, error: StoredError | None, *, now: int)`:
    only when `status == "unpacking"`: set `status` (`failed` or `cancelled`), `error`, `finished_at`,
    `expires_at = now + FILE_TTL`, `PEXPIREAT` the batch keys, `SREM batches:open`, `SREM file:{zip}:pins <batch id>`,
    `XADD` `done` to `batch:{id}:events` and `batch_done` to `session:{owner}:events` (same fields as
    `finish_batch.lua`). Returns 1, or 0 when the batch is no longer `unpacking`.
  - `TAKE_UPLOAD` and `take_upload_args(record: FileRecord, *, quota: int)`: `1` taken, `0` the file id already
    exists (nothing done), `-1` the quota would be passed (blob put on `blobs:orphan` when unreferenced, as
    `create_upload.lua`).
- The API repository's `create_batch` becomes a thin call of `create_batch_args` + `CREATE_BATCH`.
- [ ] **Step 1: Write the failing tests** (fakeredis with Lua, as the existing script tests):
  `test_create_batch_expecting_unpacking_skips_a_started_batch` (status `in_progress` → `2`, no `conv:` keys),
  `test_create_batch_expecting_unpacking_turns_it_in_progress`,
  `test_end_unpack_fails_once_and_releases_the_zip_pin` (second call returns 0; pin set no longer has the batch
  id; `done` on the batch stream; batch not in `batches:open`),
  `test_take_upload_is_idempotent_and_charges_quota_once` (second call `0`, `quota:{owner}.bytes == size`),
  `test_take_upload_over_quota_is_refused` (`-1`, no `file:{id}`).
- [ ] **Step 2: Run, expect FAIL:** `uv --directory src/backend run pytest core/tests/infra/test_scripts.py -q`
- [ ] **Step 3: Move and write the scripts and arg builders.**
- [ ] **Step 4: Run them and `api/tests/batches`, expect PASS.**
- [ ] **Step 5: Commit** `refactor(be): share the batch scripts through core`.

### Task 5: `POST /v1/batches` with `archive_file_id`

**Files:**
- Create: `src/backend/api/convertly_api/batches/lua/create_unpacking.lua`, `src/backend/api/convertly_api/common/jobs.py`
- Modify: `src/backend/api/convertly_api/batches/{schemas,service,repository,router,openapi}.py`,
  `src/backend/api/convertly_api/main.py`, `src/backend/api/convertly_api/common/errors.py`,
  `src/backend/api/convertly_api/system/{schemas,service}.py`
- Regenerate: `docs/openapi.json`, `src/frontend/src/lib/api/schema.d.ts` (`make api-types`)
- Test: `src/backend/api/tests/batches/test_zip_create.py`

**Interfaces:**
- Consumes: `UnpackJob`, `UNPACK_TASK`, `BatchRecord` zip fields (Task 1); `END_UNPACK` (Task 4).
- Produces:
  - `BatchIn.archive_file_id: str | None` (min length 1); the validator wants exactly one of `file_ids`,
    `items`, `archive_file_id`, and `targets` with `file_ids` or `archive_file_id`.
  - `common/jobs.py`: `make_unpack_broker(config: Settings) -> RedisStreamBroker` (queue name
    `keys.queue_stream("fast")`, kick only) and `async def kick_unpack(broker, job: UnpackJob) -> None`; the
    lifespan starts it as `app.state.unpack_broker` and shuts it down; a router dependency hands it to the service.
  - `repository.create_unpacking_batch(redis, batch: BatchRecord, archive: FileRecord, *, now: int) -> bool`:
    one Lua (`create_unpacking.lua`): False when the zip is gone, expired or another session's; else `HSET`
    the batch, `SADD file:{zip}:pins <batch id>`, `SADD batches:open`, `ZADD` + `PERSIST batches:owner:{owner}`.
  - `BatchSummaryOut` gains `unpack_errors: list[BatchUnpackErrorOut]` (`entry`, `target | None`, `code`,
    `message`) and `error: BatchErrorOut | None` (`code`, `message`); the `status` description names
    `unpacking`. `ErrorCode` gains `ZIP_UNSAFE`, `ZIP_TOO_LARGE`. `LimitsOut` gains `max_zip_uncompressed_size`,
    `max_zip_ratio`.
- Service `_create_from_zip(redis, body, *, owner, broker)`: the file must exist and be the session's (`404`);
  format other than `zip` is `400 invalid_field` on `archive_file_id`; a target with no source
  (`catalog.sources_for(t)` empty) is `400 unsupported` on `targets[i]`. Store the batch (`unpacking`,
  `source_archive`, `targets`, `options`), kick; on `SendTaskError` run `END_UNPACK` with
  `service_unavailable` and raise the existing `503`. Idempotency goes through the same `conversions.idempotent`
  wrapper as plan 1.
- [ ] **Step 1: Write the failing tests:** `test_zip_batch_answers_202_unpacking` (status `unpacking`, counts all
  0, `items.items == []`, one message on `queue:fast` whose payload has the batch id, nothing on `pending:`),
  `test_zip_batch_pins_the_zip` (`batch_id in SMEMBERS file:{zip}:pins`),
  `test_zip_batch_is_accepted_at_the_active_limit` (`max_active_conversions` full → still `202`),
  `test_non_zip_archive_is_400_invalid_field`, `test_unknown_target_is_400_unsupported`,
  `test_archive_file_id_with_file_ids_is_422`, `test_failed_kick_is_503_and_fails_the_batch` (monkeypatch
  `kick_unpack` to raise `SendTaskError`; `GET` shows `failed` / `service_unavailable`),
  `test_limits_report_zip_settings`.
- [ ] **Step 2: Run, expect FAIL:** `uv --directory src/backend run pytest api/tests/batches/test_zip_create.py -q`
- [ ] **Step 3: Implement.** The test client must not need a live broker: give the dependency an override in
  `api/tests/batches/conftest.py` that XADDs to fakeredis the way `RedisStreamBroker.kick` does, or a fake
  recording the jobs; the first assertion of Step 1 then reads that fake.
- [ ] **Step 4: Run, expect PASS; run `make api-types`;** `uv --directory src/backend run pytest api/tests -q`.
- [ ] **Step 5: Commit** `feat(shared): accept a zip as batch input`.

### Task 6: `DELETE` and archive names for zip batches

**Files:**
- Modify: `src/backend/api/convertly_api/batches/service.py`
- Test: `src/backend/api/tests/batches/test_zip_cancel.py`, `src/backend/api/tests/batches/test_archive.py`

**Interfaces:**
- Consumes: `END_UNPACK` (Task 4), `entry_file_id`, `BatchRecord.extracted` (Tasks 1, 3), `release_file_args`.
- `cancel`: a batch still `unpacking` → `END_UNPACK` with `cancelled` and no error, answer `200`. Any zip batch
  (after its items are cancelled): `RELEASE_FILE` (owner checked) on `entry_file_id(batch.id, i)` for `i in
  range(batch.extracted)`; `-1` (pinned) is left to the expiry sweep. Files the user uploaded are never touched.
- [ ] **Step 1: Write the failing tests:** `test_delete_while_unpacking_cancels` (status `cancelled`, zip pin
  gone, `done` event), `test_delete_releases_extracted_files_nothing_pins` (seed a zip batch in progress with
  two extracted files, one pinned by a running item: the free one's `file:` is gone, the pinned one stays, the
  zip upload stays), `test_archive_keeps_zip_folders_and_numbers_clashes` (results named `photos/a.webp`,
  `photos/a.webp`, `b.webp` → archive names `photos/a.webp`, `photos/a-1.webp`, `b.webp`).
- [ ] **Step 2: Run, expect FAIL:**
  `uv --directory src/backend run pytest api/tests/batches/test_zip_cancel.py api/tests/batches/test_archive.py -q`
- [ ] **Step 3: Implement** (if `number_clashes` already handles folder paths, the archive test passes as is:
  keep it as a guard).
- [ ] **Step 4: Run, expect PASS.**
- [ ] **Step 5: Commit** `feat(be): cancel zip batches and release their extracted files`.

### Task 7: The `convertly.unpack` task

**Files:**
- Create: `src/backend/worker/convertly_worker/unpack.py`
- Modify: `src/backend/worker/convertly_worker/app.py`, `src/backend/worker/convertly_worker/tasks.py` (`_result_name`)
- Test: `src/backend/worker/tests/test_unpack.py` (reuses `core/tests/engine/zips.py` builders: copy them into
  `worker/tests/zips.py` if cross-package test imports are not set up)

**Interfaces:**
- Consumes: everything above: `UnpackJob`, `open_zip`/`list_entries`/`extract_entry`, `entry_file_id`,
  `build_item`/`worker_converters`, `TAKE_UPLOAD`, `CREATE_BATCH(expect="unpacking")`, `END_UNPACK`, `plan_pairs`,
  `detect_format`.
- Produces: `async def unpack(payload: dict[str, JsonValue], *, redis: Redis, storage: Storage) -> None`,
  registered in `app.py` as `@broker.task(task_name=UNPACK_TASK)`.

Flow (blocking zip and file work in `asyncio.to_thread`):
1. Validate `UnpackJob` (invalid → log and return). Load the batch; not `unpacking` → return (redelivery or
   cancel). Its zip `file:` gone → `END_UNPACK` `failed` / `invalid_input`.
2. `open_zip` on `storage.path(zip.sha256)`, `list_entries(targets=len(batch.targets),
   max_items=settings.max_batch_items, max_total=settings.zip_uncompressed_limit,
   max_ratio=settings.max_zip_ratio)`. `ZipUnsafeError` / `ZipTooLargeError` / `InvalidInputError` →
   `END_UNPACK` `failed` with that code and core's message; nothing is extracted.
3. Per entry, id `entry_file_id(batch.id, entry.index)`. If `file:{id}` exists, read it and use its format
   (redelivery). Else extract to `storage.temp_path(suffix=PurePosixPath(entry.path).suffix)` with
   `budget = zip_uncompressed_limit - bytes so far`, detect the format on the staged path (unknown →
   `unpack_errors` `unknown_format`, staged file removed), `sha256_file`, `storage.save_file`, `TAKE_UPLOAD`
   (kind `upload`, name `entry.path`, `batch` set, `expires_at = now + FILE_TTL`), then `finish_save`/unlink
   exactly as `_succeed` does. `-1` → this and every remaining entry go to `unpack_errors` as
   `storage_quota_exceeded`. A lying header mid-way → `END_UNPACK` `failed` / `zip_too_large`; files already
   taken stay and expire.
4. `plan_pairs([(fmt, t) for each taken entry for t in batch.targets], batch.options, check_requirements=False)`.
   `InvalidOptionsError` → `END_UNPACK` `failed` / `invalid_options`. `Skipped` → `batch.skipped` as
   `SkippedPair`; `Failed` → `unpack_errors` with `target`. Each remaining pair: options less `dropped`,
   `validate_conversion`, `build_item(..., batch=batch.id)`; `MissingToolError` → `unpack_errors` `missing_tool`.
5. No item → `END_UNPACK` `failed` / `unsupported` ("Nothing in this zip can be converted"). Else
   `CREATE_BATCH(expect="unpacking")` with the hash fields `status=in_progress`, `skipped`, `unpack_errors`,
   `extracted`. `NOT_UNPACKING` (cancelled meanwhile) → `RELEASE_FILE` each extracted file. `SOURCE_GONE` →
   `END_UNPACK` `failed` / `invalid_input`.
6. `_result_name` keeps the source's folders: `str(PurePosixPath(source_name).with_suffix(output.suffix))`
   (plain uploads have no folder, so their names do not change).

- [ ] **Step 1: Write the failing tests** (seed: an uploaded zip `file:` + `unpacking` batch, as Task 5 stores it):
  - `test_unpack_creates_files_and_items`: zip of `photos/a.png`, `b.png`, targets `["jpg"]` → batch
    `in_progress`, two `file:` records with `kind == "upload"`, names `photos/a.png`/`b.png`, `batch` set; two
    items with `batch` set; `extracted == 2`.
  - `test_unpack_zip_slip_fails_the_batch_and_writes_nothing`: `error.code == "zip_unsafe"`, no `file:` with
    the batch, zip pin released.
  - `test_unpack_ratio_bomb_fails_zip_too_large`.
  - `test_unpack_not_a_zip_fails_invalid_input` (random bytes stored as format `zip`); the task returns normally.
  - `test_unpack_symlink_and_unknown_format_go_to_unpack_errors`: codes `skipped` and `unknown_format`, the
    good entry still becomes an item.
  - `test_unpack_same_format_pair_is_skipped`: a `.jpg` entry, target `jpg` → in `skipped`, not `unpack_errors`.
  - `test_unpack_quota_hit_fails_remaining_entries_only`: quota fits one entry of three → one item, two
    `storage_quota_exceeded`.
  - `test_unpack_redelivered_creates_no_duplicates`: run `unpack` until after the first `TAKE_UPLOAD` (patch
    `extract_entry` to raise on the 2nd call), then run it again → 2 files, `quota.bytes` = their sum, items once.
  - `test_unpack_after_cancel_releases_extracted_files`: `END_UNPACK` cancelled between extraction and
    `CREATE_BATCH` (patch hook) → no `file:` of the batch left, no `conv:`.
  - `test_unpack_skips_a_batch_past_unpacking`: status `in_progress` → nothing changes.
  - `test_result_name_keeps_zip_folders` (in `test_tasks.py`): source `photos/a.png` → `photos/a.jpg`.
- [ ] **Step 2: Run, expect FAIL:** `uv --directory src/backend run pytest worker/tests/test_unpack.py -q`
- [ ] **Step 3: Implement `unpack.py`, the task registration and `_result_name`.**
- [ ] **Step 4: Run, expect PASS;** then `uv --directory src/backend run pytest worker/tests -q`.
- [ ] **Step 5: Commit** `feat(be): unpack zip batches on the fast workers`.

### Task 8: Scheduler: unpack timeout and the zip pin

**Files:**
- Modify: `src/backend/scheduler/convertly_scheduler/batches.py`, `src/backend/scheduler/convertly_scheduler/lua/finish_batch.lua`
- Test: `src/backend/scheduler/tests/test_batches.py`

**Interfaces:**
- Consumes: `END_UNPACK` (Task 4).
- `_tick`: a batch `unpacking` with `now - created_at >= queue_timeout_seconds * 1000` → `END_UNPACK` `failed`
  / `timeout`; a younger one is skipped as today. `finish`: when `batch.source_archive` is set, add
  `file:{zip}:pins` to `KEYS` and the batch id to `ARGV`; the script `SREM`s it (no-op key otherwise, still in
  `KEYS`).
- [ ] **Step 1: Write the failing tests:** `test_unpacking_batch_times_out`,
  `test_young_unpacking_batch_is_left_alone`, `test_finish_releases_the_zip_pin`.
- [ ] **Step 2: Run, expect FAIL:** `uv --directory src/backend run pytest scheduler/tests/test_batches.py -q`
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.**
- [ ] **Step 5: Commit** `feat(be): time out stuck unpacks and unpin finished zips`.

### Task 9: Acceptance test and docs

**Files:**
- Create: `src/backend/integration_tests/test_zip_batches.py`
- Modify: `docs/info/redis-keys.md`, `docs/info/browser-flow.md`, `src/backend/AGENTS.md`,
  `docs/superpowers/specs/2026-12-15-batches-design.md` (decisions 2, 4, 5, 6 above; status stays `Approved`),
  this plan (status `Done` once merged)

- [ ] **Step 1: Write the acceptance tests**, following `test_end_to_end.py` (API client + worker + scheduler
  ticks in process): `test_zip_of_50_images_becomes_an_archive_of_50_webps` (50 tiny PNGs → 50 WebPs in the
  archive, batch `succeeded`); `test_one_corrupt_image_fails_only_its_item` (one of the 50 is junk bytes named
  `.png` → 49 WebPs, one failed item, batch `partially_succeeded`);
  `test_zip_slip_and_zip_bomb_are_refused_with_a_clear_error` (`GET` shows `failed` with `zip_unsafe` /
  `zip_too_large`); `test_batch_events_show_unpacking_then_progress` (the batch SSE snapshot says `unpacking`,
  then `batch` events, then `done`).
- [ ] **Step 2: Run, expect PASS** (the parts above are done):
  `uv --directory src/backend run pytest integration_tests/test_zip_batches.py -q`
- [ ] **Step 3: Docs:** `redis-keys.md` (the new `batch:{id}` fields `source_archive`, `targets`, `options`,
  `unpack_errors`, `error`, `extracted`; `file:{id}.batch`; the zip pin member is the batch id; the unpack task
  on `queue:fast`); `browser-flow.md` (one line: a zip can be batch input, API only for now); `src/backend/AGENTS.md`
  (`engine/zip_input.py`, `infra/items.py`, the worker's second task). `make docs-check`.
- [ ] **Step 4: `make check`, expect green.**
- [ ] **Step 5: Commit** `docs(be): document zip batch input`, push, open the stacked PR (base
  `yehor/batches-spec`), `Refs #51`.

## Not in this plan (deferred minors from the PR #121 review)

- A released held item keeps its original `created_at`, so one released near `QUEUE_TIMEOUT_SECONDS` times out
  almost at once.
- `Idempotency-Key: batch:k` on a conversion collides with key `k` on a batch (spurious `409`).
- A reused item from an earlier batch shows that batch's `batch_id` on this batch's item pages.
- The streamed stored zip uses data descriptors; some Java/streaming unzippers refuse it. No test for a blob gone
  at `storage.open`.
- Items failed by the held timeout stay on `batch:{id}:held` until a release pops them.
