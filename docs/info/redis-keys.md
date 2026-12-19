# Convertly: Redis keys

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-01 | 2026-12-19 | [Denys Shevchenko](https://github.com/LilConsul) |

What the API, the worker and the scheduler keep in Redis, and why, for the API and worker epic (#44) and its sub-issues #45–#53. Read this before implementing any of those issues, so every piece uses the same keys. Keys and readers marked *(planned)* are designed but not built yet; everything else matches the code.

> [!NOTE]
> **Built:** `session:{owner}`, `file:{id}`, `file:{id}:pins`, `file:{id}:unpacking`, `files:owner:{owner}`, `files:hash:{owner}:{sha256}`, `quota:{owner}`, `files:expiry`, `blob:{sha256}`, `blobs:orphan`, `conv:{id}`, `convs:owner:{owner}`, `convs:active:{owner}`, `convs:running`, `reuse:{owner}:{hash}`, `idem:{owner}:{key}`, `pending:{queue}:{owner}`, `pending:{queue}:sessions`, `queue:fast`, `queue:slow`, `worker:{id}`, `scheduler:lock`, `batch:{id}`, `batch:{id}:items`, `batch:{id}:held`, `batches:open`, `batches:open:{owner}`, `batches:owner:{owner}`, `conv:{id}:events`, `session:{owner}:events`, `batch:{id}:events` and `ratelimit:{scope}:{id}:{bucket}:{window}`, `metrics:{name}` (plus taskiq-redis's own `autoclaim:workers:queue:{queue}`). The API queues a submitted conversion on `pending:{queue}:{owner}` (and puts the session on `pending:{queue}:sessions`); the scheduler's dispatcher moves jobs from there into `queue:fast` or `queue:slow` round-robin across sessions, as many as the workers have free slots, and writes each waiting conversion's `queue_position`. Key names are built in `convertly_core.infra.keys` and hash fields encoded by `convertly_core.infra.records`; all times are Unix epoch **milliseconds** (UTC), both in hash fields and in sorted-set scores.
For the overall design, see [Project design](initial-project-design.md). What is stored and logged, from a user's side, is in [Privacy](privacy.md).

> [!NOTE]
> Multi-key state transitions use [Redis Functions](https://redis.io/docs/latest/develop/programmability/functions-intro/) so Redis applies them atomically. They live in one library, `convertly_core/infra/functions/lua/`: one folder per group (`common`, `events`, `files`, `conversions`, `batches`, `api`, `scheduler`), each with a `helpers.lua` and one file per function. The library and its functions carry a short hash of their text (`convertly_3f9a1c2b`, `start_3f9a1c2b`), so the libraries of two releases sit side by side while a deploy rolls. Each service loads it at startup when Redis lacks it (the AOF keeps it across restarts) and calls the functions by name (`FCALL`); a call that finds its function missing loads the library again and retries once. The scheduler deletes the library of an old release once no live worker reports it (`worker:{id}.functions`) and an hour has passed. Rate-limit counters use a transactional pipeline; the scheduler lock uses `WATCH` transactions. Below, a function is named without its hash, in lower case (`finish_batch`), or by its Python constant (`SUCCEED` for `succeed`).

> [!NOTE]
> Redis has no tables. It has keys, and each key has its own data type. To make it read like tables, keys follow the pattern `entity:{id}`: everything starting with `file:` is about files, `conv:` about conversions, and so on.
> `{owner}` always means the hash of the session token, never the token itself.

> [!IMPORTANT]
> The planned key names are proposals. Change them if implementation shows a better shape, and update this file in the same PR.

## Contents

1. [Data types](#1-data-types)
2. [One file's path through the keys](#2-one-files-path-through-the-keys)
3. [How the keys point to each other](#3-how-the-keys-point-to-each-other)
4. [Sessions and limits](#4-sessions-and-limits)
5. [Files and storage](#5-files-and-storage)
6. [Conversions and batches](#6-conversions-and-batches)
7. [Queue](#7-queue)
8. [Progress (SSE)](#8-progress-sse)
9. [Housekeeping](#9-housekeeping)
10. [Redis configuration](#10-redis-configuration)

---

## 1. Data types

| Type | What it is | Used here for |
|---|---|---|
| `HASH` | An object with fields, like a table row | Sessions, files, conversions, workers |
| `ZSET` | A sorted set: member + a score to sort by | Expiry index, listings by time |
| `SET` | A set of unique values | Pins on a file |
| `STREAM` | An append-only event log, readable from any point | The job broker, progress events |
| `LIST` | An ordered queue | Waiting jobs per session, batch items |
| `STRING` | A single value or counter | Locks, secrets, lookups, rate limits |

## 2. One file's path through the keys

```mermaid
flowchart LR
    upload["<b>Upload</b><br/><small>file:{id}<br/>blob:{sha256}.refs + 1<br/>files:expiry</small>"]
    convert["<b>Conversion</b><br/><small>conv:{id}<br/>file:{id}:pins + conv<br/>pending:{queue}:{owner}</small>"]
    queue["<b>Scheduler</b><br/><small>round-robin into<br/>queue:fast / queue:slow</small>"]
    worker["<b>Worker</b><br/><small>final status, pin removed</small>"]
    cleanup["<b>Cleanup</b><br/><small>files:expiry → unpinned?<br/>blobs:orphan → disk</small>"]

    upload --> convert --> queue --> worker --> cleanup
```

1. **Upload:** `file:{id}` is created, `blob:{sha256}.refs` goes up, the expiry goes into `files:expiry`.
2. **Conversion:** `conv:{id}` is created, the source file gets a pin in `file:{id}:pins`, the job goes into `pending:{queue}:{owner}`.
3. **Queue:** the scheduler moves jobs round-robin into `queue:fast` / `queue:slow` and writes each waiting conversion's `queue_position` and `estimated_start` to `conv:{id}` (and, when the position changes, as a `queued` event to the event streams).
4. **Worker:** takes the job from the stream, sets `stage`, `step` and `percent` in `conv:{id}` and appends a `progress` event to the event streams (§8), and at the end sets the status and removes the pin in one function (`succeed` or `finish`).
5. **Cleanup:** every `CLEANUP_INTERVAL_SECONDS` the scheduler finds expired files in `files:expiry`, drops their stale pins and deletes the unpinned ones; blobs nobody uses wait `BLOB_GRACE_SECONDS` (5 minutes) in `blobs:orphan` before they are deleted from disk.

## 3. How the keys point to each other

```mermaid
flowchart LR
    subgraph sessions["Sessions"]
        session["session:{owner}"]
    end

    subgraph files["Files and storage"]
        filesOwner["files:owner:{owner}"]
        filesHash["files:hash:{owner}:{sha256}"]
        filesExpiry["files:expiry"]
        file["file:{id}"]
        pins["file:{id}:pins"]
        blob["blob:{sha256}"]
        orphan["blobs:orphan"]
    end

    subgraph convs["Conversions and batches"]
        convsOwner["convs:owner:{owner}"]
        convsRunning["convs:running"]
        idem["idem:{owner}:{key}"]
        reuse["reuse:{owner}:{hash}"]
        conv["conv:{id}"]
        batch["batch:{id}"]
        items["batch:{id}:items"]
        held["batch:{id}:held"]
        batchesOpen["batches:open"]
        batchesOwner["batches:owner:{owner}"]
    end

    subgraph queue["Queue"]
        sessionsList["pending:{queue}:sessions"]
        pending["pending:{queue}:{owner}"]
        broker["queue:fast / queue:slow"]
    end

    subgraph progress["Progress (SSE)"]
        convEvents["conv:{id}:events"]
        sessionEvents["session:{owner}:events"]
        batchEvents["batch:{id}:events"]
    end

    worker["worker:{id}"]

    %% dotted: the key's name carries the other key's id, so it belongs to it
    session -.-> filesOwner & filesHash & convsOwner & idem & reuse & pending & sessionEvents & batchesOwner
    file -.-> pins
    conv -.-> convEvents
    batch -.-> items & held & batchEvents

    %% solid: the key's value holds the id of the other key
    filesOwner --> file
    filesHash --> file
    filesExpiry --> file
    file -- sha256 --> blob
    orphan --> blob
    pins --> conv
    conv -- "source_file, result_file" --> file
    convsOwner --> conv
    convsRunning --> conv
    idem --> conv
    reuse --> conv
    items --> conv
    held --> conv
    batchesOpen --> batch
    batchesOwner --> batch
    sessionsList --> pending
    pending --> conv
    broker --> conv
    worker -- current_jobs --> conv
```

- **Dotted arrow:** the key's name carries the other key's id, so it belongs to it. Everything with `{owner}` in its name belongs to one session; `file:{id}:pins` belongs to one file.
- **Solid arrow:** the key's value holds the id of the other key. `file:{id}` stores the `sha256` of its blob; `pending:{queue}:{owner}` stores conversion ids.
- `conv:{id}` is the hub: the queue, the pins, the indexes, batches and workers all point to it, and it points back to its source and result files.
- Not drawn, because nothing points to them: `ratelimit:*` (per session or IP, see section 4), `scheduler:lock` and `metrics:*`.

> [!TIP]
> Deleting goes against the arrows. A `file:{id}` can go only when its pins are empty, and a `blob:{sha256}` only when no `file:{id}` points to it any more.

## 4. Sessions and limits

Who the user is and how much they may do. There are no accounts, only anonymous sessions (#52).

| Key | Type | Holds | Written by | Read by | Lifetime |
|---|---|---|---|---|---|
| `session:{owner}` | `HASH` | `created_at`, `last_seen` (for sliding expiry). The token is never stored, only its hash in the key name. | API, on the first state-changing request or `GET /v1/session` | API, on every request with a session | TTL 7 days, renewed on every request |
| `ratelimit:{scope}:{id}:{bucket}:{window}` | `STRING` | Request counter (`INCR`, one `rate_limit` call for all of a request's buckets). `scope` is `session` (`id` = owner) or `ip` (`id` = the client IP, IPv6 as its `/64`); `bucket` is `session`, `upload`, `write` or `read`; `window` is the epoch minute | API (`RateLimitMiddleware`, before routing) | API (`RateLimitMiddleware`: `429` when over the limit, `X-RateLimit-*` headers) | TTL = the rest of its window (at most 60 s) |

## 5. Files and storage

File records are kept apart from the bytes. The bytes are on disk once per hash, under `blobs/ab/cd/<sha256>` (#46).

| Key | Type | Holds | Written by | Read by | Lifetime |
|---|---|---|---|---|---|
| `file:{id}` | `HASH` | `owner`, `name`, `size`, `format`, `sha256` (which blob), `created_at`, `expires_at`, `kind` (`upload` / `result`), `batch` (the batch id when the file was extracted from a zip input; set by the worker's unpack task on files it stores as entries) | API on upload, worker for results and zip entries; deleted by the API (`DELETE /v1/files/{id}`) and the scheduler (expiry sweep) | API, worker, scheduler | Until `expires_at` and while unpinned. A result's `expires_at` is its conversion's finished `expires_at` (`FILE_TTL_SECONDS` after it finished). A zip entry's `expires_at` is `FILE_TTL_SECONDS` from when it was stored |
| `files:expiry` | `ZSET` | member = file id, score = `expires_at`. One `ZRANGEBYSCORE` returns everything expired. | API, worker add; API (`DELETE`) and scheduler remove | Scheduler, every minute | Permanent; members leave with their files |
| `file:{id}:pins` | `SET` | Conversion ids using the file. While not empty, the file is never deleted, even when expired. | API adds on `POST /v1/conversions`; removed when the conversion finishes: worker (`SUCCEED`, `FINISH`), API (`CANCEL`), scheduler (`FINISH` from the dispatcher and recovery); scheduler clears stale pins (a conversion that finished or is gone) | Scheduler, before deleting | While jobs are active |
| `file:{id}:unpacking` | `SET` | Ids of the zip batches still `unpacking` this zip (an upload given as `archive_file_id`). While not empty, `RELEASE_FILE` keeps the file, even when expired, so the zip outlives the wait for the worker. Only the batch's own functions change it, so the expiry sweep never has to judge a member. | API adds the batch id on `POST /v1/batches` with `archive_file_id` (`store_unpacking`); `create_unpacked` removes it once the worker created the batch's items (they pin their own files, so the zip can be deleted while they convert), `end_unpack` when the unpack fails, is cancelled or times out | `RELEASE_FILE` (API, worker, scheduler) | While a batch unpacks the zip |
| `files:owner:{owner}` | `ZSET` | member = file id, score = `created_at` | API on upload, worker for results and for the files it takes from a zip (`TAKE_UPLOAD`); API (`DELETE`, a zip batch's cancel), worker (an unpack that ends early) and scheduler remove | API: `GET /v1/files` (keyset pages, drops ids whose `file:{id}` is gone) | Together with the files |
| `files:hash:{owner}:{sha256}` | `STRING` | file id. Whether this session already has this content, so the frontend can skip the upload. | API on upload; API (`DELETE`) and scheduler delete it with the file | API: the dedup check in `POST /v1/files` (the list's `sha256` filter walks `files:owner` instead) | Key expiry set to the file's `expires_at` (`PXAT`), so a hit is always an unexpired file; deleted with the file |
| `quota:{owner}` | `HASH` | `bytes`: the sum of the `size` of the session's file records, uploads and results (a shared blob counts for each file). Never below 0; a key at 0 is deleted. | Every function that takes or releases a file reference: the `take_file` helper (API upload, worker `SUCCEED` and `TAKE_UPLOAD`, which refuses a zip entry over `SESSION_STORAGE_QUOTA`) adds, `RELEASE_FILE` (API `DELETE`, the end of an unpacking batch (`end_unpacking`: API cancel, worker, scheduler timeout), scheduler expiry sweep) subtracts | API, before an upload's body is read (`bytes` + `Content-Length`, else + `MAX_UPLOAD_SIZE`, over `SESSION_STORAGE_QUOTA` is `413 storage_quota_exceeded`) and again atomically in `create_upload` with the real size (a dedup hit always passes); a result is never refused, so it may take the session past the quota | Expiry = the latest `expires_at` of the files it counted (`PEXPIREAT`, `GT` once it has one) |
| `blob:{sha256}` | `HASH` | `size`, `refs` (reference count across all sessions), `created_at` | API and worker (`refs + 1`); API (`DELETE`) and scheduler (expiry sweep) (`refs - 1`); deleted by the scheduler together with the blob on disk | Scheduler | Until the scheduler deletes the blob from disk |
| `blobs:orphan` | `ZSET` | member = sha256, score = when `refs` reached 0 | Whoever takes `refs` to 0 adds it: API (`DELETE`), scheduler (expiry sweep, and reconciliation for a leaked `blob:` hash at 0). An upload refused for the storage quota adds its blob when no `blob:{sha256}` exists (the bytes were just stored and nothing references them; `CLAIM_ORPHAN` treats the missing hash as `refs` 0). An upload or result with the same content removes it (API, worker); the scheduler removes it when it deletes the blob. | Scheduler | `BLOB_GRACE_SECONDS` (5 minutes), then deleted from disk if `refs` is still 0 |

> [!IMPORTANT]
> A file reference is taken and released in one place each, shared by every service. Taking one (an upload, a result) creates `file:{id}` and its index entries, does `refs + 1`, removes the blob from `blobs:orphan` and adds the file's `size` to `quota:{owner}`. Releasing one (`DELETE` in the API, the expiry sweep in the scheduler) deletes `file:{id}` and its index entries, does `refs - 1` and, at 0, adds the blob to `blobs:orphan`, and subtracts the `size` from `quota:{owner}`, all in the same function. Only the scheduler deletes blobs from disk.

> [!NOTE]
> **Who deletes what.** The scheduler cleans up every `CLEANUP_INTERVAL_SECONDS` (`convertly_scheduler.cleanup`):
> 1. **Expired files.** For each member of `files:expiry` with a score up to now, it first drops the stale pins of `file:{id}:pins` (a conversion that finished or whose `conv:{id}` is gone; a queued or running one keeps its pin), then runs `RELEASE_FILE` without an owner check. A file still pinned stays and is released on the first run after its conversion ends.
> 2. **Orphan blobs.** For each member of `blobs:orphan` older than `BLOB_GRACE_SECONDS`, the scheduler's `claim_orphan` deletes `blob:{sha256}` and the orphan entry only if `refs` is still 0 (an upload of the same content in between took it off the list, so it is kept); only then is the file moved aside and, unless `blob:{sha256}` exists again by then (an upload or a result took it right after the claim; the file is put back), deleted from disk. An upload or a result that found its blob already stored keeps its staged copy until its function has taken the reference and puts it back if the blob is gone. It logs the bytes freed.
> 3. **Work dirs** (`work/<conv id>`) older than the grace whose conversion is not `in_progress` with a live `worker:{id}` (the worker removes its own when a job ends; this catches those of dead workers).
>
> Every `RECONCILE_INTERVAL_SECONDS` (an hour) it also checks the disk against Redis: files in `blobs/` older than the grace without a `blob:{sha256}` hash are deleted (claimed with `CLAIM_ORPHAN` first, so a concurrent upload keeps its blob), `blob:` hashes with `refs <= 0` missing from `blobs:orphan` are added to it, and staged files in `tmp/` older than the grace are deleted.

> [!TIP]
> Redis key TTLs are not used for file expiry: Redis would drop the record but leave the bytes on disk, and expiry notifications are not guaranteed to arrive. The scheduler sweeps `files:expiry` instead.

## 6. Conversions and batches

The state of every job. `GET /v1/conversions/{id}` reads from here (#47, #51).

| Key | Type | Holds | Written by | Read by | Lifetime |
|---|---|---|---|---|---|
| `conv:{id}` | `HASH` | `owner`, `source_file`, `source_format`, `target`, `converter`, `options` (public JSON), `sealed_secrets` (credentials encrypted with `JOB_SECRET_KEY` and bound to the conversion ID, when needed), `queue`, `status`, progress as `stage` (`queued` from submit and `REQUEUE`, `converting` from `START`, `packaging` while the worker stores the result; `SUCCEED` and `FINISH` leave it, and the API reports `stage` = `status` once finished), `step` (a free-text label from the converter, for example `frame 2 of 5`; set by `PROGRESS` and removed when a report carries none, and by `START`, `SUCCEED` and `REQUEUE` (which also clears `percent`); `FINISH` leaves it) and `percent`, `result_file`, `errors` (JSON list of `{code, message}`), `report` (JSON, set by `SUCCEED` when the converter reported something, for example a WebP's savings and SSIM), `request_id`, `attempts` (starts so far; a job runs only as attempt `attempts + 1`), `worker` (the worker running the current attempt; it holds the lease while `worker:{id}` lives), `cancel` (`1` once the API's `CANCEL` asked a running conversion to stop, else `0`; the worker polls it every `CANCEL_POLL_SECONDS`), `reuse_key` (SHA-256 of source content hash + target + options + converter + `convertly_core.__version__`; names `reuse:{owner}:{hash}`, set by the API on create), `queue_position`, `estimated_start` (when it should start, epoch ms, from the jobs ahead, the live slots and the queue's average run time; written with `queue_position`, absent while that cannot be told, removed with it), `batch` (the batch that created it, if any; its events then carry `batch_id`; a later batch that reuses it lists it with that later batch's id on its own pages, and it emits nothing more), `queued_at` (when it joined its pending list: the submit, or a batch item's release from `held`; absent while held; the queue timeout counts from it), `created_at`, `started_at`, `finished_at`, `expires_at`; a batch item starts with stage `held` until it is released (see `batch:{id}:held`); `queue_position` is the conversion's place in its queue while it waits (1 starts next), written by the scheduler every tick for the first 1000 waiting conversions and removed by `START`, `SUCCEED`, `FINISH` and `CANCEL` | API, scheduler, worker | API, worker | Until then no TTL, and `expires_at` is the submit time + `FILE_TTL_SECONDS` (only reported). The function that finishes it (`SUCCEED`, `FINISH`, the queued branch of `CANCEL`) sets `expires_at` to `finished_at` + `FILE_TTL_SECONDS` (`finished_expiry`) before it emits, and `PEXPIREAT`s the hash to it |
| `convs:running` | `ZSET` | member = conversion id, score = `started_at` of its current attempt. The scheduler finds conversions whose worker is gone here. | Worker adds on start (`START`); removed when the conversion succeeds, fails, is cancelled or is requeued (worker, API, scheduler); the scheduler's recovery also drops an entry whose conversion is no longer `in_progress` (`DROP_STALE_RUNNING`) | Scheduler | Permanent; members leave when their attempt ends |
| `convs:owner:{owner}` | `ZSET` | member = conversion id, score = `created_at` (for paginated `GET /v1/conversions`) | API (on create: `PEXPIREAT` to the new `expires_at` with `GT`); `SUCCEED`, `FINISH` and `CANCEL` add the finished conversion back (score `created_at`, in case the index expired while it queued or ran) and set the index's expiry to its `expires_at` (plainly when it has none, `GT` otherwise) | API: `GET /v1/conversions` walks it newest first (score, then id) and `ZREM`s ids whose `conv:{id}` is gone; the session events snapshot | At least as long as every finished conversion it lists; entries are pruned lazily by the list walk, never by age. A conversion still queued or running past `FILE_TTL_SECONDS` with no newer submit may be missing until it finishes |
| `convs:active:{owner}` | `SET` | member = conversion id of each of the session's queued or running conversions, for the active-conversions limit (`MAX_ACTIVE_CONVERSIONS`) | API on create (`create_conversion` adds the new id); `SUCCEED`, `FINISH` and the queued branch of `CANCEL` remove it; `REQUEUE` keeps it. `create_conversion` first drops the members the API listed whose `conv:{id}` is gone or not `not_started` / `in_progress`, so a lost removal heals itself | API on create: `SCARD` at the limit is `429 active_conversions_limit` with `Retry-After`, nothing stored; a reuse hit or an idempotent replay never runs the function, so it always passes | TTL = session TTL, set (`PEXPIRE`) on every create |
| `idem:{owner}:{key}` | `HASH` | `body_hash` (SHA-256 of the request body), `conv_id`, `state` (`processing` / `done`). `key` is `conversion:{header}` for `POST /v1/conversions` and `batch:{header}` for `POST /v1/batches`, so the same header on both never collides. Claimed (`processing`) by the `Idempotency-Key` header, set `done` with the conversion (or batch) id after it is created, deleted when the request fails or its conversion expired | API | API | TTL 60 seconds while `processing` (a request killed before it completes frees the key soon), then `IDEMPOTENCY_TTL_SECONDS` (24 hours) from `done` |
| `reuse:{owner}:{hash}` | `STRING` | conversion id. Same file + target + options + converter version within a session returns the finished result at once. | Worker, after success (`SUCCEED`) | API on `POST /v1/conversions`: a hit that is still `succeeded`, owned by the session and with an unexpired result is returned as is (`202`, nothing queued); anything else creates a new conversion | `PXAT` the finished conversion's `expires_at`, which is also the result's |
| `batch:{id}` | `HASH` | `owner`, `status` (`unpacking` while a zip batch waits to be unpacked, then `in_progress` until the scheduler sets the final one: `succeeded`, `partially_succeeded`, `failed` or `cancelled`), `created_at`, `finished_at`, `expires_at` (both set when final), `summary` (JSON counts and percent the scheduler last published, so it publishes only changes; reads use it, at most a tick old), `skipped` (JSON list of `{file_id, target, code, message}`: pairs planned but not converted, `same_format` or `unsupported`; counted as `skipped`, never a failure), `failed` (JSON list of `{file_id, target, converter}`: pairs that could not start because no live worker has the converter, answered as `missing_tool`; counted as `failed`), `released_at` (when the `release_held` helper last released an item, or the worker created a zip batch's items; the held timeout counts from it, else from `created_at`), `counted_at` and `counted_at_event` (when the scheduler last counted the items, and the newest `session:{owner}:events` id that count saw, or its own `batch` event when nothing else came in between; it counts again after a newer event, or once the count is a minute old). `DELETE /v1/batches/{id}` runs `cancel_batch`: it deletes `batch:{id}:held` and cancels every unfinished item as `CANCEL` does, in one call; a batch still `unpacking` is ended `cancelled` by `end_unpack` first. **Zip-input fields** (set by the API when `archive_file_id` is given, carried to the worker's unpack task): `source_archive` (file id of the uploaded zip), `targets` (JSON list of target format names), `options` (JSON dict of converter options), `request_id` (the submitting request's id; the scheduler puts it in the `UnpackJob`), `kicked_at` (set by the scheduler, through `mark_kicked` and only while the batch is `unpacking`, once it has queued the `convertly.unpack` task; unset means not queued yet, so the next tick queues it). **Zip unpack result fields** (set by the worker, with `create_unpacked` or `end_unpack`): `unpack_errors` (JSON list of `{entry, code, message}` for zip entries that could not become files: `skipped` (a link or encrypted entry, the message says which; folders and junk are dropped silently), `unknown_format`, `storage_quota_exceeded` (counted as `failed`; the others as `skipped`); an entry taken as a file whose pair cannot run is in `skipped` or `failed`, as in a file batch), `error` (JSON `{code, message}` for the whole batch when it fails; a `BatchErrorCode`: `zip_unsafe`, `zip_too_large`, `invalid_input`, `invalid_options`, `unsupported`, `missing_tool`, `storage_quota_exceeded`, `storage_full` (the disk would drop below `MIN_FREE_SPACE` for the next entry), `timeout`, `unpack_lost` (the unpacking worker stopped `JOB_MAX_ATTEMPTS` times), `internal_error`; entry codes are an `UnpackErrorCode`), `extracted` (integer: one past the highest zero-based index of a zip entry taken as a file, so `entry_file_id(batch_id, i)` for `i < extracted` locates every extracted file; not a count — junk, directories and skipped entries leave gaps; `TAKE_UPLOAD` advances it with every file it takes, so whoever ends the batch finds every file), `unpack_attempts` (how many times a worker unpacking the zip stopped, counted by the scheduler's recovery; the batch fails at `JOB_MAX_ATTEMPTS`). Counts are never kept as counters: the API and the scheduler compute them from the items (`convertly_core.infra.batches`) | API (`create_batch` for a file batch, `store_unpacking` to store a zip batch `unpacking`), worker (`unpack.py`: `create_unpacked`, `end_unpack`), scheduler (`kicked_at`, the final status) | API, scheduler, worker | No TTL while open; once final, `PEXPIREAT` the latest `expires_at` of its items |
| `batch:{id}:items` | `LIST` | Every conversion id of the batch in submit order, reused earlier conversions included | API (create for file batches); worker (`unpack.py`'s `create_unpacked` call for zip batches) | API (status, item pages, archive), scheduler | Together with the batch |
| `batch:{id}:held` | `LIST` | Items not released to the queue yet, in order: `not_started` conversions with stage `held`, not on a pending list and not in `convs:active:{owner}`. The `release_held` helper pops the head while the owner has free active slots (`MAX_ACTIVE_CONVERSIONS` minus `convs:active:{owner}`): stage `queued`, into the active set and onto `pending:{queue}:{owner}`; a head whose conversion is gone or finished (cancelled) is just popped | API (create, which releases what fits at once), scheduler (release every tick) | Scheduler | Until empty |
| `batches:open` | `SET` | Ids of batches not finished yet (`unpacking` included) | API (create, the `open_batch` helper) | Scheduler, every tick | Permanent; members leave when final (the `end_batch` helper) |
| `batches:open:{owner}` | `SET` | Ids of the owner's batches not finished yet, a zip batch from its submit (it counts while it unpacks); the `open_batch` helper (in `create_batch` and `store_unpacking`) refuses a batch when it has `MAX_OPEN_BATCHES` (`429 open_batches_limit`), after dropping the listed ones that are gone or final. The worker's `create_unpacked` for a zip batch's items checks no limit (the batch is counted already) | API (create), worker (unpack) | API (create) | `PEXPIRE` to `SESSION_TTL_SECONDS` on every create; members leave in the `end_batch` helper (`finish_batch`, `end_unpack`) |
| `batches:owner:{owner}` | `ZSET` | member = batch id, score = `created_at` (for `GET /v1/batches`) | API (create, which `PERSIST`s it), scheduler (`PERSIST` on every tick of an open batch of the owner; `finish_batch` sets it to expire with the finished batch, `GT` once it has a TTL) | API | No TTL while any batch of the owner is open; then until its latest finished batch expires |

`status` moves `not_started` → `in_progress` → `succeeded` / `failed` / `cancelled`, only through the compare-and-set functions in `convertly_core.infra.functions.conversions` (`START`, `SUCCEED`, `FINISH`, `CANCEL`, `REQUEUE`), and never leaves a finished status. The one move back is a retry: `REQUEUE` moves `in_progress` → `not_started` (keeping `attempts`) after a crash or a lost worker, until `JOB_MAX_ATTEMPTS` starts; then the conversion fails (#48). The scheduler's `recover_lost_jobs` (every `CLEANUP_INTERVAL_SECONDS`) does this for every `convs:running` member whose `worker:{id}` key has expired: it requeues (clearing `worker`, `step`, `percent` and `started_at` and setting `stage` back to `queued`, so no stale progress is reported), fails it with `conversion_failed` once `attempts` reached `JOB_MAX_ATTEMPTS`, or cancels it when `cancel` is set. It does the same for a conversion whose worker is still alive but no longer runs it (a Redis call that failed or was retried left the lease behind): the worker's last beat came after the start (`beat_at` > `started_at`), the start is more than two heartbeats old, and `current_jobs` does not list it.

A conversion with a password skips result reuse. Submissions using credentials, including batches, skip idempotency. Each retry creates a fresh submission and Redis stores no request digest for it. A ZIP batch temporarily keeps its encrypted options in `batch:{id}.sealed_secrets`. Once unpacking succeeds, each item gets its own encrypted options and the batch field is removed. Unpacking failure and cancellation also remove it. The encrypted conversion options stay with the conversion through queueing and retries. `SUCCEED`, `FINISH` and the queued branch of `CANCEL` remove them. If a worker cannot decrypt them, it logs the configuration problem and records `conversion_failed`. Rotating `JOB_SECRET_KEY` makes outstanding credentials unreadable.

A conversion does not wait in a queue forever (for instance when no worker serves it): every `CLEANUP_INTERVAL_SECONDS` the scheduler's `fail_waiting_too_long` walks both queues' `pending:{queue}:sessions` and each session's `pending:{queue}:{owner}` (in chunks of 500) and fails every `not_started` conversion that has waited `QUEUE_TIMEOUT_SECONDS` (24 hours) or more since `queued_at` (else `created_at`) with `FINISH` (`failed`, code `timeout`): unpinned, taken off its pending list and left to expire like any finished conversion. Held batch items are on no pending list, so `fail_held_too_long` does the same for the held items of every owner whose open batches released nothing for `QUEUE_TIMEOUT_SECONDS` (the latest `released_at`, else `created_at`, across the owner's open batches: free slots go to the owner's oldest batch first, so a later batch waits on the earlier ones): a session that keeps releasing never times out.

Batches (#51) are moved on by the scheduler's `batches` job, every `SCHEDULER_TICK_SECONDS`: for each member of `batches:open` it releases held items into the owner's free active slots (`RELEASE_HELD`); then, when `session:{owner}:events` has an event newer than `counted_at_event` (every item change appends one) or `counted_at` is a minute old, it computes the counts from the items, appends a `batch` event when they changed (`publish_batch`), and once no item is held, queued or running sets the final status (`finish_batch`). A batch whose `batch:{id}` is gone just leaves `batches:open`.

Cancelling (`DELETE /v1/conversions/{id}`, #47) runs `CANCEL`: a `not_started` conversion becomes `cancelled` at once (unpinned, taken off `pending:{queue}:{owner}`, `expires_at` set to `FILE_TTL_SECONDS` after now and `PEXPIREAT` to it); an `in_progress` one only gets `cancel = 1`, and its worker, which polls the flag every `CANCEL_POLL_SECONDS`, kills the running program and finishes it `cancelled` with `FINISH`; a finished one is left as it is. `START` returns `-1` (cancel) only for a `not_started` conversion with `cancel = 1`; a copy of a running attempt is skipped as usual.

## 7. Queue

Two stages: a fair queue per session, then the taskiq broker that workers take jobs from (#47, #48).

| Key | Type | Holds | Written by | Read by | Lifetime |
|---|---|---|---|---|---|
| `pending:{queue}:{owner}` | `LIST` | One session's waiting conversion ids; `queue` is `fast` or `slow`. A retried conversion goes to the front. | API on `POST /v1/conversions` (`RPUSH`); worker and scheduler on a retry (`LPUSH`: `REQUEUE`, and recovery's `REPEND` for a dead consumer's job that never started); scheduler pops the head after kicking it (`ADVANCE`, only if the head is still that id); removed when a queued conversion is cancelled (API's `CANCEL`) or failed (`FINISH` from the dispatcher and recovery) | Scheduler (peeks the head with `LINDEX`; reads the first ones for queue positions) | Until handed to the broker |
| `pending:{queue}:sessions` | `LIST` | Sessions that currently have waiting jobs, each once; the scheduler goes round this list: it takes the head session's first job, then moves the session to the back (`LMOVE ... LEFT RIGHT`) or drops it when its list is empty (`ADVANCE`) | API on `POST /v1/conversions` (when the session is not on it), scheduler, worker (on a retry) | Scheduler | While the session has waiting jobs |
| `queue:fast`, `queue:slow` | `STREAM` | taskiq `RedisStreamBroker` messages. Two task kinds share `queue:fast`: (1) **Conversions** (`convertly.convert`): the core `Job` plus `schema_version`, placed by the scheduler's dispatcher from `pending:{queue}:{owner}`. `queue:slow` is preferred for inputs of `SLOW_QUEUE_MIN_SIZE` bytes or more and converters with `queue = "slow"`, `queue:fast` for the rest; (2) **Unpack** (`convertly.unpack`): the `UnpackJob` (batch id, request id), kicked by the scheduler's batches job onto `queue:fast` on its first tick after a batch is submitted with `archive_file_id` (the API only stores the batch `unpacking`); `batch:{id}.kicked_at` keeps it from being kicked twice, and a failed send is retried on the next tick. Unpack jobs are not counted against `MAX_ACTIVE_CONVERSIONS`, never on `pending:` lists, `convs:active` or `convs:running`, and have no synthetic `conv:{id}`. The API uses the other queue when only its live workers list the converter; answers `501 missing_tool` only when both queues' live workers list their converters and none has this one; one worker process serves one queue (`WORKER_QUEUE`; the `worker` and `worker-slow` services). Workers read one message at a time through the consumer group `workers`, each as a consumer named after its `worker:{id}`, and acknowledge when the job ends; an unacknowledged job goes to another worker after an idle timeout. The scheduler's recovery removes a consumer whose `worker:{id}` is gone (`XGROUP DELCONSUMER`) after acknowledging its messages (an unpack message goes back on the stream with `XADD` first, so another worker unpacks the zip); one whose attempt never started (`REPEND`: `not_started`, `attempts = attempt - 1`, not on its pending list) goes back to the front of `pending:{queue}:{owner}` first. | Scheduler (the dispatcher kicks conversions; the batches job kicks unpacks; recovery acks a dead consumer's messages and deletes it; an unpack message is added to the stream again first) | Workers; scheduler (`XINFO GROUPS` for free slots, `XINFO CONSUMERS`, `XPENDING`) | Trimmed to about `QUEUE_MAXLEN` entries on every enqueue (acknowledged entries are never deleted, so this bounds the stream) |

> [!NOTE]
> The scheduler hands the broker only as many jobs as there are free worker slots. That is what keeps one session's 500-file batch from starving everyone else. Free slots of a queue are the summed `concurrency` of the live `worker:{id}` whose `queue` is that queue, minus `pending + lag` of the stream's `workers` group (`XINFO GROUPS`; no stream or group counts as 0, a nil `lag` as `XLEN`). The order is peek, kick, then advance: a scheduler that dies after the kick kicks the same attempt again, and `START` skips the copy.

## 8. Progress (SSE)

*Built: `conv:{id}:events`, `session:{owner}:events` (#50) and `batch:{id}:events` (#51).* Event logs the API streams to the browser. A stream entry id is the SSE `id:`, so a client resumes with `Last-Event-ID`. Entries hold the raw fields `event` (`progress` / `done`), `conversion_id`, `stage`, `step`, `percent`, `queue_position`, `status`, `result_file`, `errors` and, for a batch item, `batch_id`; batch entries hold `event` (`batch`, then `done` on the batch's stream or `batch_done` on the session's), `batch_id`, `status` and, for `batch`, `summary` (JSON counts and percent); the API turns them into the public events and sends a `snapshot` first.

| Key | Type | Holds | Written by | Read by | Lifetime |
|---|---|---|---|---|---|
| `conv:{id}:events` | `STREAM` | `progress` / `done` events of one conversion | The functions: API (submit, `CANCEL`), worker (`START`, `PROGRESS`, `SUCCEED`, `FINISH`, `REQUEUE`), scheduler (`queued` with `queue_position`, only when it changes) | API: `GET /api/v1/conversions/{id}/events` (snapshot, progress, `done`, then closes) | `XADD MAXLEN ~ 1000`; expires at the conversion's `expires_at` |
| `session:{owner}:events` | `STREAM` | The same events, plus each batch's `batch` and `batch_done` entries, so the frontend keeps one connection instead of one per job | The same functions, in the same call | API: `GET /api/v1/events` | `XADD MAXLEN ~ 1000`; `PEXPIRE` to `SESSION_TTL_SECONDS` on every write |
| `batch:{id}:events` | `STREAM` | `batch` entries (the counts and percent, appended only when they changed) and the final `done` | Scheduler (`convertly_scheduler.batches`, every tick; `done` from `finish_batch`) | API: `GET /v1/batches/{id}/events` | `XADD MAXLEN ~ 1000`; expires with the batch |

> [!IMPORTANT]
> Each API process runs **one** background reader that follows every stream its clients watch in a single `XREAD BLOCK`, and hands events out through asyncio queues. One blocking read per client would hold one Redis connection per open tab.

## 9. Housekeeping

Which processes are alive and which one is in charge (#48).

| Key | Type | Holds | Written by | Read by | Lifetime |
|---|---|---|---|---|---|
| `worker:{id}` | `HASH` | `queue`, `concurrency`, `current_jobs` (JSON list of the conversion ids this process is running, rewritten by every beat), `beat_at` (when that beat took `current_jobs`), `started_at` (when the worker started), `converters` (JSON list of the names of the converters whose requirements are met on this worker, sorted), `functions` (the Redis Functions library this worker calls, `convertly_<hash>`) | Worker (heartbeat every `WORKER_HEARTBEAT_SECONDS`) | API: `/v1/ready` (`queue`: counts live workers per queue), `GET /v1/queue` and `/metrics` (`queue`, `concurrency`, `current_jobs`), `GET /v1/formats`, `GET /v1/converters` (`converters`, via `worker_converters`) and conversion submit (`queue`, `converters`: which queue can run a converter); scheduler: free slots (`queue`, `concurrency`), recovery (whether the worker lives, `beat_at` and `current_jobs`, dead stream consumers), dead work dirs, old functions libraries (`functions`: never deleted while reported) | TTL three heartbeats, renewed by each heartbeat |
| `autoclaim:workers:queue:{queue}` | `STRING` | taskiq-redis's lock around its `XAUTOCLAIM` of messages idle longer than its idle timeout (10 minutes), so one worker at a time claims them; not built by `convertly_core.infra.keys` | Workers (taskiq-redis) | Workers (taskiq-redis) | Held for one claim; a TTL of `AUTOCLAIM_LOCK_SECONDS` (30 s, the broker's `unacknowledged_lock_timeout`) frees it when its worker is killed while holding it |
| `scheduler:lock` | `STRING` | Holder id of the one running scheduler, `hostname:pid:uuid`; a second copy waits | Scheduler (`SET NX PX`; renewed and released only by its holder through `WATCH` transactions) | Scheduler | `SCHEDULER_LOCK_SECONDS` TTL, renewed every `SCHEDULER_TICK_SECONDS` |
| `metrics:{name}` | `HASH` | One metric per hash (`convertly_core.infra.metrics`); a field joins label values with `\|`, a histogram field ends in a bucket bound in ms, `inf` or `sum` (ms), buckets not cumulative. `conversions` (`{converter}\|{queue}\|{status}`), `failures` (`{converter}\|{code}`), `retries` (`{converter}\|{queue}`), `wait` (histogram, `{converter}\|{queue}`, first attempt only), `run` (histogram, `{converter}\|{queue}\|{status}`, last attempt), `queue` (`{queue}\|wait_ms`, `{queue}\|run_ms`: moving averages, weight 0.2), `batches` (`created\|{kind}`, `finished\|{status}`), `dispatched` (`{queue}`) | The functions, atomically with the change they count: `start`, `finalize` (`succeed`, `finish`, `cancel`, `cancel_batch`), `requeue`, `create_batch`, `store_unpacking`, `end_batch`; the scheduler `HINCRBY`s `dispatched` | API: `/metrics` (outside `/api/`, never routed by nginx), `GET /v1/queue`; scheduler: `estimated_start` | Permanent (bounded: labels × buckets) |

## 10. Redis configuration

Redis is the source of truth here, not a cache, so both compose files configure it as one (#48):

| Setting | Why |
|---|---|
| `appendonly yes`, `appendfsync everysec`, a named volume for `/data` | RDB snapshots alone lose the last minutes of jobs, sessions and progress on a restart |
| `maxmemory` with `maxmemory-policy noeviction` | An LRU policy would silently drop queued jobs and sessions; with `noeviction` writes fail and the API answers `503` |
| A health check that the API, workers and scheduler wait for | Nothing starts against a Redis that is not ready |
