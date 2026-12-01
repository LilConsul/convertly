# Convertly: Redis keys

> **Status:** planned, not implemented yet · **Source:** the API and worker epic (#44) and its sub-issues #45–#53

What the API, the worker and the scheduler keep in Redis, and why. Read this before implementing any of the API issues, so every piece uses the same keys.
For the overall design, see [Project design](project-design.md).

> [!NOTE]
> Redis has no tables. It has keys, and each key has its own data type. To make it read like tables, keys follow the pattern `entity:{id}`: everything starting with `file:` is about files, `conv:` about conversions, and so on.
> `{owner}` always means the hash of the session token, never the token itself.

> [!IMPORTANT]
> Key names here are proposals. Change them if implementation shows a better shape, and update this file in the same PR.

## Contents

1. [Data types](#1-data-types)
2. [One file's path through the keys](#2-one-files-path-through-the-keys)
3. [Sessions and limits](#3-sessions-and-limits)
4. [Files and storage](#4-files-and-storage)
5. [Conversions and batches](#5-conversions-and-batches)
6. [Queue](#6-queue)
7. [Progress (SSE)](#7-progress-sse)
8. [Housekeeping](#8-housekeeping)
9. [Redis configuration](#9-redis-configuration)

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
    worker["<b>Worker</b><br/><small>conv:{id}:events<br/>final status, pin removed</small>"]
    cleanup["<b>Cleanup</b><br/><small>files:expiry → unpinned?<br/>blobs:orphan → disk</small>"]

    upload --> convert --> queue --> worker --> cleanup
```

1. **Upload:** `file:{id}` is created, `blob:{sha256}.refs` goes up, the expiry goes into `files:expiry`.
2. **Conversion:** `conv:{id}` is created, the source file gets a pin in `file:{id}:pins`, the job goes into `pending:{queue}:{owner}`.
3. **Queue:** the scheduler moves jobs round-robin into `queue:fast` / `queue:slow` and writes queue positions to the event streams.
4. **Worker:** takes the job from the stream, writes progress to `conv:{id}:events`, and at the end sets the status and removes the pin in one Lua script.
5. **Cleanup:** the scheduler finds expired files in `files:expiry` and deletes the unpinned ones; blobs nobody uses wait 5 minutes in `blobs:orphan` before they are deleted from disk.

## 3. Sessions and limits

Who the user is and how much they may do. There are no accounts, only anonymous sessions (#52).

| Key | Type | Holds | Written by | Read by | Lifetime |
|---|---|---|---|---|---|
| `session:{owner}` | `HASH` | `created_at`, `last_seen` (for sliding expiry). The token is never stored, only its hash in the key name. | API, on the first state-changing request or `GET /v1/session` | API, on every request with a session | TTL 7 days, renewed on every request |
| `ratelimit:{scope}:{id}:{window}` | `STRING` | Request counter (`INCR`); `scope` is `session` or `ip` | API | API (`429` when over the limit) | TTL = window length |

## 4. Files and storage

File records are kept apart from the bytes. The bytes are on disk once per hash, under `blobs/ab/cd/<sha256>` (#46).

| Key | Type | Holds | Written by | Read by | Lifetime |
|---|---|---|---|---|---|
| `file:{id}` | `HASH` | `owner`, `name`, `size`, `format`, `sha256` (which blob), `expires_at`, `kind` (`upload` / `result`) | API on upload; worker for results | API, worker, scheduler | Until `expires_at` and while unpinned |
| `files:expiry` | `ZSET` | member = file id, score = `expires_at`. One `ZRANGEBYSCORE` returns everything expired. | API, worker | Scheduler, every minute | Permanent; members leave with their files |
| `file:{id}:pins` | `SET` | Conversion ids using the file. While not empty, the file is never deleted, even when expired. | API adds on `POST /v1/conversions`; worker removes when the job ends | Scheduler, before deleting | While jobs are active |
| `files:owner:{owner}` | `ZSET` | member = file id, score = `created_at` | API | API (quota, listings) | Together with the files |
| `files:hash:{owner}:{sha256}` | `STRING` | file id. Whether this session already has this content, so the frontend can skip the upload. | API on upload | API: `GET /v1/files?sha256=` and the check in `POST /v1/files` | Until the file's `expires_at` |
| `blob:{sha256}` | `HASH` | `size`, `refs` (reference count across all sessions), `created_at` | API, worker, scheduler | Scheduler | While `refs > 0` |
| `blobs:orphan` | `ZSET` | member = sha256, score = when `refs` reached 0 | Scheduler | Scheduler | 5-minute grace period, then deleted from disk |

> [!TIP]
> Redis key TTLs are not used for file expiry: Redis would drop the record but leave the bytes on disk, and expiry notifications are not guaranteed to arrive. The scheduler sweeps `files:expiry` instead.

## 5. Conversions and batches

The state of every job. `GET /v1/conversions/{id}` reads from here (#47, #51).

| Key | Type | Holds | Written by | Read by | Lifetime |
|---|---|---|---|---|---|
| `conv:{id}` | `HASH` | `owner`, `source_file`, `target`, `options`, `status`, `progress` (`stage`, `percent`), `result_file`, `errors`, `attempts`, `cancel` flag, `created_at`, `started_at`, `finished_at`, `expires_at` | API, scheduler, worker | API, worker | Until `expires_at` |
| `convs:owner:{owner}` | `ZSET` | member = conversion id, score = `created_at` (for paginated `GET /v1/conversions`) | API | API | Together with the conversions |
| `idem:{owner}:{key}` | `HASH` | `body_hash` (catches the same key with a different body), `conv_id`, `state` (`processing` / `done`) | API | API | TTL 24 hours |
| `reuse:{owner}:{hash}` | `STRING` | conversion id. Same file + target + options + converter version within a session returns the finished result at once. | Worker, after success | API on `POST /v1/conversions` | Until the result's `expires_at` |
| `secret:{conv_id}` | `STRING` | A PDF or archive password, kept out of the queue message | API | Worker (`GETDEL`, read once) | Short TTL, deleted on read |
| `batch:{id}` | `HASH` | `owner`, `status`, counts (done / failed / total), `created_at`, `expires_at` | API, worker | API | Until `expires_at` |
| `batch:{id}:items` | `LIST` | Conversion ids of the batch, in order | API | API, scheduler | Together with the batch |

`status` moves `not_started` → `in_progress` → `succeeded` / `failed` / `cancelled`, only through a compare-and-set Lua script, and never moves back (#48).

## 6. Queue

Two stages: a fair queue per session, then the taskiq broker that workers take jobs from (#47, #48).

| Key | Type | Holds | Written by | Read by | Lifetime |
|---|---|---|---|---|---|
| `pending:{queue}:{owner}` | `LIST` | One session's waiting conversion ids; `queue` is `fast` or `slow` | API on `POST /v1/conversions` | Scheduler | Until handed to the broker |
| `pending:{queue}:sessions` | `LIST` | Sessions that currently have waiting jobs; the scheduler goes round this list | API, scheduler | Scheduler | While the session has waiting jobs |
| `queue:fast`, `queue:slow` | `STREAM` | taskiq `RedisStreamBroker` messages: the core `Job` plus `schema_version`. Workers read through a consumer group and acknowledge when the job ends; an unacknowledged job goes to another worker after an idle timeout. | Scheduler | Workers | Trimmed after acknowledgement |

> [!NOTE]
> The scheduler hands the broker only as many jobs as there are free worker slots. That is what keeps one session's 500-file batch from starving everyone else.

## 7. Progress (SSE)

Event logs the API streams to the browser. A stream entry id is the SSE `id:`, so a client resumes with `Last-Event-ID` (#50).

| Key | Type | Holds | Written by | Read by | Lifetime |
|---|---|---|---|---|---|
| `conv:{id}:events` | `STREAM` | `progress` / `done` events: `stage`, `percent`, `queue_position` | Worker, scheduler (positions) | API: `GET /v1/conversions/{id}/events` | `MAXLEN ~1000`, TTL until `expires_at` |
| `session:{owner}:events` | `STREAM` | The same events plus `conversion_id`, `batch_id`. The frontend keeps one connection instead of one per job. | Worker, scheduler | API: `GET /v1/events` | `MAXLEN`, TTL like the session |
| `batch:{id}:events` | `STREAM` | Combined batch progress (done / total) and `done` | Worker | API: `GET /v1/batches/{id}/events` | Until the batch's `expires_at` |

> [!IMPORTANT]
> Each API process runs **one** background reader that follows every stream its clients watch in a single `XREAD BLOCK`, and hands events out through asyncio queues. One blocking read per client would hold one Redis connection per open tab.

## 8. Housekeeping

Which processes are alive and which one is in charge (#48).

| Key | Type | Holds | Written by | Read by | Lifetime |
|---|---|---|---|---|---|
| `worker:{id}` | `HASH` | `queues`, `concurrency`, `current_jobs`, `started_at` | Worker (heartbeat) | API: `/v1/ready`, `GET /v1/queue` | Short TTL, renewed by heartbeat |
| `scheduler:lock` | `STRING` | Process id of the one running scheduler; a second copy waits | Scheduler | Scheduler | Short TTL, renewed |
| `metrics:{name}` | `HASH` | Counters by label (`converter`, `code`): wait time, run time, failures | Workers | API: `/metrics` (internal, not exposed by nginx) | Permanent |

## 9. Redis configuration

Redis is the source of truth here, not a cache, so both compose files configure it as one (#48):

| Setting | Why |
|---|---|
| `appendonly yes`, `appendfsync everysec`, a named volume for `/data` | RDB snapshots alone lose the last minutes of jobs, sessions and progress on a restart |
| `maxmemory` with `maxmemory-policy noeviction` | An LRU policy would silently drop queued jobs and sessions; with `noeviction` writes fail and the API answers `503` |
| A health check that the API, workers and scheduler wait for | Nothing starts against a Redis that is not ready |
