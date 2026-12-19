# Batches: many files or a zip in one request, one archive out

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Approved | 2026-12-15 | 2026-12-17 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

Design for issue [#51](https://github.com/LilConsul/convertly/issues/51), stream D of the
[API epic overview](2026-12-09-api-epic-remaining-overview.md). Decision 7 of that overview (counts, zip extraction,
batch TTL) is settled here.

## Intent

A user converts many files in one go and gets one archive back: a batch resource with combined status, combined
progress (polling and SSE) and a single download. The first users are scripts and API clients. A multi-file web
flow will come later, on top of the same endpoints. The browser MVP (#61–#64) stays single-file and does not depend
on this.

The batch is a thin layer over ordinary conversions. Every item is a normal `conv:{id}`, so it gets the same
validation, fair scheduling, retries, recovery, cancel and reuse as a single conversion. The batch adds no new path
through the worker.

## Goals

- `POST /v1/batches` from uploaded files (`file_ids` + shared `targets`/`options`, or `items` with per-item
  overrides) or from an uploaded zip. Answers `202` + `Location`.
- `GET /v1/batches/{id}`: status, counts, combined percent, and a paginated item list.
- `GET /v1/batches/{id}/archive`: every successful result zipped and streamed on the fly, with unique names.
- `GET /v1/batches/{id}/events`: combined progress over SSE. The session stream `GET /v1/events` carries batch
  summary events as well.
- `DELETE /v1/batches/{id}`: cancel the remaining items.
- A batch bigger than the session's free active-conversion slots runs in portions (below), with the portions
  visible in progress.
- Limits (items, total bytes, zip size and entries) are settings and are reported by `GET /v1/limits`.
- Acceptance from #51: a zip of 50 images becomes one archive of 50 WebPs; one corrupt image fails only its
  item; zip-slip and zip-bomb uploads are refused with a clear error; the batch SSE stream shows combined progress.

## Non-goals

- Frontend work. The web UI keeps its single-file flow; a multi-file UI is a later frontend issue.
- Archive formats other than zip for input (tar, 7z belong to #36, a converter, not batch input).
- Resumable or ranged archive downloads: the archive is generated on the fly, so it has no `ETag` and no `Range`.
  This is the stated exception to #46 and the docs say so.
- Batch-level reuse or deduplication beyond what each item already gets from `reuse:{owner}:{hash}`.

## Anti-goals

- A batch must never starve other sessions. Its items go through `pending:{queue}:{owner}` and the round-robin
  dispatcher like any conversion.
- A batch must never let a session hold more than `MAX_ACTIVE_CONVERSIONS` queued or running conversions.
- The API must never do CPU-heavy work in a request: zip extraction runs on a worker.
- Batch counts must never drift from the items' real state. They are computed, never incremented.
- One bad file must never fail the batch: errors are per item.

## Approaches considered

**A. A thin index over ordinary conversions, counts computed on read** (chosen). `batch:{id}` holds the batch's
own fields, `batch:{id}:items` lists conversion ids in order. Counts and percent are computed by loading the items'
hashes (one pipeline). The scheduler releases held items into free slots and publishes batch summary events. Of
the worker's Lua, only `emit_fn.lua` changes (it tags item events with `batch_id`).

**B. Counters kept in `batch:{id}`**, incremented by `SUCCEED`, `FINISH`, `CANCEL`, `REQUEUE` and recovery.
O(1) reads, but every finish path gains batch logic, and any missed or doubled path (a retry, recovery, a double
cancel) leaves a counter wrong for good, so it would also need reconciliation. Rejected.

**C. A batch as one worker job** that converts its files one after another. Rejected: it bypasses fair scheduling
and per-item progress, and one crash takes the whole batch down.

The user picked A.

## Decisions taken in the conversation

- **Portions under the active limit (the user's call).** Items count against `MAX_ACTIVE_CONVERSIONS` one by one,
  but a batch larger than the free slots is not refused. All its item records are created at once; as many as
  there are free slots (the limit minus the session's `convs:active:{owner}` size) go to the queue, the rest wait
  in the batch with stage `held` and do not count yet. When an item finishes, its slot frees and the next held item
  is released. The portion is whatever is free, not a fixed 10: a session with 3 single conversions running gives
  its batch 7. Progress shows it (for example "10 running, 30 waiting, 10 done").
- **No reserved slots.** While a batch holds every slot, a single `POST /v1/conversions` from the same session gets
  `429 active_conversions_limit` with `Retry-After`. A reserve can be added later if the web flow needs one.
- **Zip extraction is a worker job** (`convertly.unpack` on the fast queue). The batch reports `unpacking` until
  its items exist.
- **Counts are computed on read** (approach A).
- **The archive is generated on the fly**, without `ETag` or `Range`.
- **`MAX_BATCH_ITEMS` defaults to 500.**
- **Reuse core's batch rules, change nothing in the CLI (the user's call, after review).** Planning uses the
  CLI's rules from `convertly_core.engine.batch`, lifted into `plan_pairs`, which works on formats and reads no
  files; archive names are numbered by the same rule as CLI outputs (`number_clashes`: `a.webp`, `a-1.webp`).
  The batch counts (`infra/batches.py`) stay apart from the CLI's `Tally` (`engine/batch_events.py`): `Tally`
  counts finished items only and cannot hold the live states (`held`, `queued`, `running`, `cancelled`), and its
  shape is the CLI's `--json` output. They share the meaning of `skipped`, which is never a failure.

## Decisions taken during plan-2 implementation

- **Decision 2 (plan 2). Pairs go where a file batch puts them, entry-level errors into `unpack_errors`.**
  The extracted files' (file, target) pairs are planned exactly as plan 1 plans a file batch's
  (`plan_pairs`, then `convertly_core.infra.items.plan_batch_items`): a same-format or unsupported pair becomes a
  `SkippedPair` in `skipped`, and a pair no worker can run a `FailedPair` in `failed` (`missing_tool`), each with
  the extracted file's id. `unpack_errors` holds only what kept an entry from becoming a file: symlink, directory,
  encrypted, unknown format, quota hit — each `{entry, code, message}`. Per-entry codes: `skipped` (a directory, a
  symbolic link, an entry that names no file, or an encrypted entry, whose message says "… is encrypted"),
  `storage_quota_exceeded`, `unknown_format`. There is no `encrypted` code.

- **Decision 4 (plan 2). The batch gets a batch-level `error` field.**  `BatchOut.error` (a `StoredError`:
  `code` + `message`) appears when the whole batch fails. Batch-level codes: `zip_unsafe`, `zip_too_large`,
  `invalid_input` (not a zip or corrupt), `invalid_options`, `unsupported` (nothing usable), `timeout`,
  `internal_error` (unexpected worker crash). `internal_error` is set when
  an unexpected exception escapes the unpack task; the worker logs it and ends the batch failed rather than leaving
  it stuck in `unpacking` for the scheduler timeout.

- **Decision 5 (plan 2). Compression-ratio check only for entries of 1 MiB or more.**  (`RATIO_MIN_SIZE = 1 << 20`
  in `convertly_core/engine/zip_input.py`.) A 2 KB blank BMP or text file compresses past 100× and is not a
  bomb; the declared-total limit and real-byte counting still cap every entry regardless of size.

- **Decision 6 (plan 2). Extracted file ids are derived.**  `entry_file_id(batch_id, index)` =
  `uuid5(NAMESPACE_URL, f"convertly:{batch_id}:{index}").hex`. The batch stores `extracted` (one past the
  highest zip entry index taken), so `DELETE` finds every extracted file without an extra key. `extracted` is
  not a count: junk, directories and skipped entries leave gaps in the index sequence.

- **Decision 7 (plan 2). A zip batch counts against `MAX_OPEN_BATCHES` from its submit.**  The API checks the
  limit when it stores the batch `unpacking` (`create_batch.lua` with no items, `429 open_batches_limit` over it) and adds
  it to `batches:open:{owner}`, so a session cannot get past the limit with zips that have not unpacked yet. The
  worker's `create_batch.lua` for its items checks no limit again (the batch is counted already), and both
  `finish_batch.lua` and `end_unpack.lua` take it out (`end_batch_fn.lua`). The limit check is `open_batch_fn.lua`,
  embedded in `create_batch.lua`. Its held items wait for a slot from the moment the worker
  created them (`released_at`), not from the submit.

- **R6. The zip stays pinned while the batch unpacks.**  The zip's pin member is the batch id. The scheduler's
  expiry sweep keeps it while the batch is `unpacking`. `create_batch.lua` drops it when the worker creates the
  items, which pin their own files, so the zip can be deleted while they convert (the sweep drops one whose batch
  is past `unpacking`); `end_unpack.lua` drops it when the unpack ends the batch (failed, cancelled, timed out).

- **R5. `core` gained a `zip` format in a new `archive` category.**  `convertly_core/formats/archive.py`
  (class `Zip`, family `ArchiveFormat` in `formats/base.py`). A zip given to the CLI's `convert` now says
  "unsupported" instead of "cannot tell what kind of file".

## Design

### Resource and statuses

Batch status:

| Status | Meaning |
|---|---|
| `unpacking` | Zip input only: the unpack job has not created the items yet |
| `in_progress` | At least one item is not finished |
| `succeeded` | Every item succeeded (skipped pairs aside) |
| `partially_succeeded` | Some items succeeded, some failed or were cancelled |
| `failed` | No item succeeded and at least one failed (also: the unpack job failed, or the zip had no usable entry) |
| `cancelled` | Cancelled with `DELETE` and no item succeeded |

The final status comes from the counts alone, whatever the reason items stopped: all succeeded is `succeeded`;
some succeeded is `partially_succeeded`; none succeeded is `failed` when at least one failed, else `cancelled`. So
a `DELETE` after some items succeeded ends `partially_succeeded` and the archive still has those results, and a
`DELETE` after only failures ends `failed`.

An item whose `conv:{id}` is gone (a reused older conversion that expired before the batch finished) counts as
`failed` and is left out of the archive; the item page shows it as gone with its id.

Counts (in `GET`, in the snapshot and in summary events): `total`, `held`, `queued`, `running`, `succeeded`,
`failed`, `cancelled`. `queued` is `not_started` and not held; `running` is `in_progress`. Combined `percent` is the
mean of the items' percents, with a finished item counting 100 and a held or queued one 0. Weighting by bytes is
left out on purpose: item percents are not comparable across converters anyway.

### Item stage `held`

`ProgressStage` and the public `StageOut` gain `held`: a batch item created but not yet released to the queue.
A held conversion is `not_started`, is not on any `pending:` list, is not in `convs:active:{owner}`, and has no
`queue_position`. `GET /v1/conversions/{id}` shows it as stage `held` with `batch_id` set. This is an addition to
the public enum, so the frontend types regenerate.

`conv:{id}` gains an optional field `batch` (the batch id). `ConversionOut` gains `batch_id` (nullable). Items stay
listed in `GET /v1/conversions` like any conversion. Filtering that list by batch is left out for now.

### Redis keys

Replace the planned rows in `redis-keys.md` §6 and §8 with these and mark them built:

| Key | Type | Holds | Written by | Read by | Lifetime |
|---|---|---|---|---|---|
| `batch:{id}` | `HASH` | `owner`, `status` (only `unpacking`, `in_progress`, or the final status once known), `source_archive` (file id, zip input only), `targets`/`options` (JSON, zip input only, for the unpack job), `unpack_errors` (JSON list of `{entry, code, message}`), `error` (JSON `{code, message}`, set when the whole batch fails), `extracted` (zip input: one past the highest entry index taken as a file, not a count; junk, directories and skipped entries leave gaps), `created_at`, `finished_at`, `expires_at`, `summary` (JSON of the counts and percent last published, so the scheduler publishes only changes) | API (create, cancel), worker (unpack), scheduler (release, summary, final status) | API, scheduler | No TTL while open; once final, `PEXPIREAT` the latest `expires_at` of its items |
| `batch:{id}:items` | `LIST` | Conversion ids in order | API (create) or worker (unpack) | API (status, item pages, archive), scheduler | Same as the batch |
| `batch:{id}:held` | `LIST` | Ids of items not yet released, in order | Create (API or unpack); the scheduler and the create script pop it; `DELETE` empties it | Scheduler | Deleted when empty |
| `batches:open` | `SET` | Ids of batches not finished yet | Create adds; the scheduler removes when it sets the final status | Scheduler, every tick | Permanent; members leave when final |
| `batches:owner:{owner}` | `ZSET` | member = batch id, score = `created_at` | API (create), scheduler (final: `PEXPIREAT` with `GT`) | API: `GET /v1/batches` | Like `convs:owner:{owner}` |
| `batch:{id}:events` | `STREAM` | `batch` summary events and the final `done` | Scheduler | API: `GET /v1/batches/{id}/events` | `XADD MAXLEN ~ 1000`; expires with the batch |

Key builders go into `convertly_core.infra.keys`, the record into `convertly_core.infra.records` (`BatchRecord`).

### Creating a batch

`POST /v1/batches`, body one of:

```json
{"file_ids": ["f1", "f2"], "targets": ["webp"], "options": {"quality": 80}}
{"items": [{"file_id": "f1", "targets": ["webp"], "options": {}}, {"file_id": "f2", "targets": ["avif"]}]}
{"archive_file_id": "z1", "targets": ["webp"], "options": {"quality": 80}}
```

- Exactly one of `file_ids`, `items`, `archive_file_id`. Top-level `targets` and `options` are the defaults; an
  item's own `targets`/`options` replace them (no deep merge). Each (file, target) pair is one item, so two files
  and two targets make four items.
- Every pair is planned before anything is stored, by the CLI's batch rules (`plan_pairs`, without the
  requirements check: workers have the tools). Pairs sharing options are planned together, per target:
  - an option applies where it fits: a converter that lacks it, or for which it does not apply to the target,
    leaves it out, and so does one that rejects its value; the item stores the given options less those;
  - only a value every converter holding the option rejects, or an option no converter of the batch has, refuses
    the whole request (`400 invalid_options`, `target` `options.quality`, or `items[3].options.quality` for an
    item's own options);
  - a pair that needs no conversion (`same_format`) or has none (`unsupported`) is skipped, not refused: it is
    listed in `skipped` with its code and counted in `counts.skipped`, and never fails the batch. A batch in
    which every pair is skipped is `400 unsupported` (`target` `targets`).
  Queue choice and reuse then go through `plan_item` as for `POST /v1/conversions`.
- Over `MAX_BATCH_ITEMS`, or the sources' total size over `MAX_BATCH_BYTES`, is `400 batch_too_large`.
- A pair that hits `reuse:{owner}:{hash}` uses the earlier succeeded conversion as the item (its id goes into
  `batch:{id}:items`, it gets no `batch` field and counts as succeeded).
- One Lua script (`create_batch.lua`, in `convertly_api/batches/lua/`) creates `batch:{id}`, every item's
  `conv:{id}` (stage `held`, `batch` set), pins every source, fills `batch:{id}:items` and `batch:{id}:held`, adds
  to `batches:open` and `batches:owner:{owner}`, then releases as many held items as there are free slots with
  the same release logic the scheduler uses. Its keys are many, but all are passed in `KEYS`.
- `Idempotency-Key` is supported with the same mechanism as conversions; `idem:{owner}:{key}` records the batch id
  (the record gains a `kind` or a second field, the builder's call).
- Answers `202`, `Location: /api/v1/batches/{id}`, `Retry-After: 1`, body `BatchOut`.

Zip input (`archive_file_id`): the zip is first uploaded with `POST /v1/files` like any file and must have format
`zip`. The API checks targets only against the format registry (each target must be reachable from at least one
format), stores `batch:{id}` with status `unpacking` and the request id, and pins the zip (the pin member is the
batch id). Then `202` as above. The API queues nothing: the scheduler's `batches` job, which already walks
`batches:open` every tick, kicks a `convertly.unpack` task (payload: the batch id and request id) onto `queue:fast`
for an `unpacking` batch it has not kicked yet, then sets `batch:{id}.kicked_at` (only while still `unpacking`). A
failed send leaves `kicked_at` unset and is retried on the next tick; a send whose mark was lost is repeated, which
the idempotent unpack absorbs. So only the scheduler puts tasks on the queues, and no batch can be stored but never
queued. The cost: unpacking starts up to one scheduler tick later.

*Builder-check call:* the unpack job is **not** a conversion and does not go through `pending:` lists, the
dispatcher, `convs:active`, `START` or `convs:running`, all of which expect a `conv:{id}`. A synthetic conversion
would leak into `GET /v1/conversions` and the session events. Instead:

- It is a second task name on the fast workers. It is not counted against `MAX_ACTIVE_CONVERSIONS`, so a session
  at the limit still gets its zip accepted (its items are then held until slots free). One unpack per request and
  the `upload`/`write` rate limits bound it.
- The dispatcher's free-slot count already includes it (it reads the stream group's `pending + lag`).
- A crashed worker's unpack message is put back on the stream by the scheduler's recovery: when it removes the dead
  consumer it `XADD`s the message again and acknowledges the old entry (a conversion message goes back to its
  session's pending list instead). The unpack is idempotent: entry file ids are derived from the batch id and the
  entry index, `TAKE_UPLOAD` takes nothing twice for an id that already exists, and item creation is skipped once
  the batch is past `unpacking`. A failure in the middle of the extraction ends the batch and releases the files
  taken.
- The scheduler's `batches` job fails a batch still `unpacking` after `QUEUE_TIMEOUT_SECONDS` with `timeout`
  (counted from `created_at`, kicked or not), and then does not kick it.

### Unpacking a zip (worker)

The `convertly.unpack` task:

1. Opens the zip from storage and checks it against the limits before writing anything: usable entry count
   times the number of targets up to `MAX_BATCH_ITEMS` (items, not entries, are what the limit caps), declared total uncompressed size up to `MAX_ZIP_UNCOMPRESSED_SIZE`, and the
   compression ratio of each entry of 1 MiB or more (`RATIO_MIN_SIZE`) up to `MAX_ZIP_RATIO`. Over any of them the batch fails with `zip_too_large` (bomb).
2. For each entry: a path that is absolute, has `..`, a drive letter or a backslash escape is fatal for the whole
   batch (`zip_unsafe`: zip-slip is an attack, not a bad file). Symlinks and directories are skipped and reported
   as `skipped`. Hidden and system junk (`__MACOSX/`, `.DS_Store`, `Thumbs.db`) is skipped silently.
3. Extraction streams each entry into storage, never past its declared size (`zipfile` stops there). An entry
   holding more than it declared (a lying header) then fails its CRC check and the batch fails with
   `invalid_input`, as for a corrupt zip.
4. Each entry becomes a `file:{id}` (kind `upload`, its name the entry's path inside the zip with every segment
   sanitized like an upload name, and a new optional
   field `batch` with the batch id) through `TAKE_UPLOAD`. These files are ordinary uploads otherwise: listed in
   `GET /v1/files`, expiring after `FILE_TTL_SECONDS`. Entries count against the storage quota; a quota hit fails
   the remaining entries with `storage_quota_exceeded`, not the batch.
5. Each entry's format is detected, and each (entry, target) pair is validated like a file-based item. Per pair,
   not per entry: an entry gets items for the targets it can reach, and each target it cannot reach (or that
   equals its format) goes into `skipped`, and a pair no worker can run into `failed`, as in a file batch;
   options apply where they fit, as in a file batch. None of these fail the batch.
6. The items are created with the same `create_batch` logic (status `unpacking` → `in_progress`); if no entry is
   usable the batch fails.

The safety checks (path rules, ratio, real-size counting) live in `convertly_core/engine/zip_input.py` (pure, no
Redis) so the CLI can reuse them. The item-building logic `POST /v1/batches` uses (check, queue choice, record)
lives in `convertly_core/infra/items.py` (`build_item`, `entry_file_id`, `worker_converters`), called by both
the API and the unpack worker.

### Releasing held items (scheduler)

A new periodic job `batches` runs every tick (`SCHEDULER_TICK_SECONDS`, 1 s by default). For each id in
`batches:open`:

1. **Release.** One Lua script (`release_held.lua`, shared in `convertly_core/infra/lua/`): free = limit minus
   `SCARD convs:active:{owner}` (after the same stale-member cleanup `create_conversion.lua` does). Pop up to free
   ids from `batch:{id}:held`; for each, set stage `queued`, add to `convs:active:{owner}`, `RPUSH` to its
   `pending:{queue}:{owner}`, join the rotation, emit the `queued` progress event. Skip ids whose `conv:{id}` is
   gone or already finished.
2. **Summary.** Load the items' hashes (one pipeline), compute counts and percent. If they differ from `summary`,
   store them and `XADD` a `batch` event to `batch:{id}:events` and `session:{owner}:events`.
3. **Finish.** When `held + queued + running` is 0 and the batch is not `unpacking`: set the final status,
   `finished_at`, `expires_at` (the latest item `expires_at`), `PEXPIREAT` the batch keys, `XADD` a `done` event to
   both streams, and remove it from `batches:open`.

The queue-timeout sweep also covers held items: a held item of a batch created `QUEUE_TIMEOUT_SECONDS` or more
ago fails with `timeout`, so a batch can never wait forever.

The per-tick cost is O(items of open batches). With `MAX_BATCH_ITEMS` at 500 this is fine for now; if it grows,
the job can recompute only batches whose items emitted an event since the last tick. That optimisation is left out.

### Reading

- `GET /v1/batches/{id}`: `BatchOut` with `id`, `status`, `counts`, `percent`, `created_at`, `finished_at`,
  `expires_at`, `unpack_errors`, `archive` (href, present once at least one item succeeded and the batch is
  final), and `items`: the first page of items as `ConversionOut`, with `next`/`prev` links. Another session's batch
  is `404`.
- `GET /v1/batches/{id}/items?start=&limit=`: the item pages (`window_of` over the ids in list order).
- `GET /v1/batches`: the session's batches, newest first, keyset-paginated over `batches:owner:{owner}`.

### Archive

`GET /v1/batches/{id}/archive` streams a zip of every succeeded item's result, built on the fly (stored, not
compressed, since most targets are already compressed; the builder may compress text targets). Names are the
results' names, with the folder path from the zip input kept; a clash gets the first free `-1`, `-2` before the extension, numbered like CLI outputs (`number_clashes`).
No `ETag`, no `Range`, `Content-Disposition: attachment; filename="<batch id>.zip"`. Before the batch is final the
answer is `409 batch_not_finished`; with no succeeded item, `404`. Results that expired in the meantime are left
out. The response documents both exceptions to #46.

### SSE

`GET /v1/batches/{id}/events` uses the existing `events` service and shared reader: a `snapshot` (the `BatchOut`
summary without items), then `batch` events (counts and percent) and a final `done`, after which it closes. Item
detail (each file's own progress) stays on the session stream and on each conversion's stream, which already carry
it.

On the session stream `GET /v1/events`, `done` keeps meaning "a conversion finished", so batch events there get
names of their own: `batch` (summary) and `batch_done` (final status), both with `batch_id`. A page needs one
connection. The session `snapshot` stays conversions only; a client that reconnects reads `GET /v1/batches` for
open batches.

Item progress and `done` events gain `batch_id` (nullable). `emit_fn.lua` writes it when `conv:{id}` has a `batch`
field (it already reads that hash for `expires_at`, so no new key). This is the one change to the worker-side Lua;
the scripts that call `emit` stay as they are.

### Cancel

`DELETE /v1/batches/{id}`: a batch still `unpacking` ends `cancelled` at once (`END_UNPACK`; the worker then
stores nothing). Otherwise cancel every held item at once (stage → `cancelled`, unpinned) and
run `CANCEL` on each queued or running item. Running items stop through the existing worker poll. Answers `202`
while items are still running, `200` when everything is already finished. Results that succeeded are kept and stay
in the archive. Files extracted from a zip input (`file:{id}` with this `batch`) that no conversion pins any more
are released at once with `RELEASE_FILE`; one still pinned by a running item is left to the expiry sweep, which
releases it after its pin drops. Files the user uploaded are left alone. After a normal finish, extracted files are
not released early: they expire like any upload, so a retry with other targets can reuse them.

### Multi-target `POST /v1/conversions`

#47 says several targets create a batch. Returning a batch from that route would turn its response into a union of
`ConversionOut` and `BatchOut`, which complicates every generated client. The design keeps that route
single-target: more than one target stays `400 batch_not_supported`, and the message now points to
`POST /v1/batches`. The issue line is closed by that pointer; reopen if a client really needs the shortcut.

### Errors

New `ErrorCode`s, each with its `...HttpError` subclass: `batch_too_large` (400), `batch_not_finished` (409),
`zip_unsafe` and `zip_too_large` (stored on the batch, not HTTP errors of the request, since the zip is checked by
the worker). Per-entry codes in `unpack_errors` (each with the entry path): `skipped`, `storage_quota_exceeded`,
`unknown_format` (an encrypted entry is `skipped`, message "… is encrypted").
Batch-level codes on `batch:{id}.error`: `zip_unsafe`, `zip_too_large`, `invalid_input`, `invalid_options`,
`unsupported`, `missing_tool` (no pair of the zip can run), `timeout`, `internal_error` (unexpected worker crash — ends the batch `failed` instead of leaving it
in `unpacking` for the timeout). The batch-level `timeout` reuses the existing code.

### Settings and limits

New settings in `convertly_core.settings` and `.env.example`, all reported by `GET /v1/limits`:

| Setting | Default | Meaning |
|---|---|---|
| `MAX_BATCH_ITEMS` | 500 | Items per batch, and entries per zip |
| `MAX_BATCH_BYTES` | `SESSION_STORAGE_QUOTA` | Total source bytes per batch |
| `MAX_ZIP_UNCOMPRESSED_SIZE` | `SESSION_STORAGE_QUOTA` | Total uncompressed bytes of a zip input |
| `MAX_ZIP_RATIO` | 100 | Largest compression ratio of one entry |

## Plans

Two plans:

1. **Batches from files:** keys and records, `held` stage, `create_batch`, the scheduler job (release, summary,
   finish, queue timeout), `GET`/list/items, archive, SSE, `DELETE`, limits, `redis-keys.md`, docs, the
   `batch_not_supported` pointer.
2. **Zip input:** the `core` safety module, the `convertly.unpack` task, `unpacking` status, `unpack_errors`, the
   zip-slip and zip-bomb tests, the 50-image acceptance test.

## Left to the builder

- ~~Module layout of the new `batches/` API domain~~ (done: `api/convertly_api/batches/`).
- ~~How `idem:` records a batch id~~ (done: same `idem:` hash, `conv_id` field holds the batch id).
- ~~Where the shared item-building function and zip safety module live in `core`~~ (done: `infra/items.py` and `engine/zip_input.py`; see Decisions taken during plan-2 implementation).
- Whether the archive compresses text targets (not done; stored uncompressed for now).
- ~~Test fixtures~~ (done: plan-2 task tests cover zip-slip, ratio bomb, real-size, symlink, encrypted, corrupt).
