# Live progress over SSE: design

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-10 | 2026-12-10 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

Stream A of the [API epic overview](2026-12-09-api-epic-remaining-overview.md); tracks
[#50](https://github.com/LilConsul/convertly/issues/50). The body of #50 is the requirements list; this document
records the decisions made on top of it and what is in and out of scope.

## Why

The frontend's progress bar ([#62](https://github.com/LilConsul/convertly/issues/62)) is the last backend blocker
on the epic's main "Done when" line: upload, convert with a live progress bar, download. Today the core reports
progress (`report_progress`, `run_job(progress=)`), but the worker passes no callback, so `conv:{id}` only ever
shows `start`/0 and `done`/100, and there is no way to push anything to a browser.

## Goals

- A conversion's progress reaches the browser live: queue position while waiting, real percentages while
  converting, then exactly one terminal event.
- One SSE connection per browser session carries every conversion of that session (browsers allow six HTTP/1.1
  connections per origin).
- Reconnecting with `Last-Event-ID` continues without gaps or duplicates; connecting after a job finished still
  delivers its `done`.
- One Redis connection per API process for all open streams, whatever the number of clients.
- Polling (`GET /v1/conversions/{id}`) shows the same stage and percent as the stream.

## Non-goals

- `GET /v1/batches/{id}/events` and `batch:{id}:events`: they come with batches (#51).
- In-memory fallback without Redis: the in-memory broker from #48 does not exist.
- HTTP/2 and TLS in nginx: #52.
- Frontend `EventSource` code: #62.
- Real progress numbers for converters other than `image`: they arrive with those converters (#22 family).
- An automated real-stack test through nginx: #53.
- Mixed-version deploys and old data: nothing is deployed yet. API, worker and scheduler ship together; old
  `conv:{id}` hashes with core stage names (`start`, `done`, `encode`) are not mapped and may be flushed. No
  fallback synthesises `done` for a conversion an older worker finished.

## Anti-goals

- Progress must never fail or slow a conversion: a Redis error while reporting is logged and dropped.
- A lost terminal event: a client must never wait forever on a conversion that ended.
- Per-client blocking reads in Redis (one connection per open tab).

## Constraints

- Keys follow [`docs/info/redis-keys.md`](../../info/redis-keys.md) §8; that file changes in the same PR.
- The core stays transport-free: `Progress(fraction, stage)` and `ProgressCallback` do not change. The callback
  runs synchronously in the converting thread.
- The shared Redis client in the API has `socket_timeout = redis_timeout_seconds`, too short for a blocking read.
- Every status change already goes through a Lua script in `convertly_core.infra.scripts` (`START`, `SUCCEED`,
  `FINISH`, `CANCEL`, `REQUEUE`) or the scheduler's `_SET_POSITION`. Callers: worker `tasks.py`, API
  `conversions/repository.py`, scheduler `dispatcher.py` and `recovery.py`.
- New response shapes go through Pydantic models so they land in `docs/openapi.json` and the frontend types
  (`make api-types`).

## Approaches

### Stage vocabulary (decided: A)

- **A. Public stages plus a separate raw step (chosen).** `stage` is a fixed enum; the converter's own step
  (`decode`, `encode`) travels in an optional `step`. The frontend gets a closed set it can build UI on, and new
  converters add steps without changing the contract. Cost: a mapping, and `stage` in `GET /conversions/{id}`
  changes values (breaking, but no client reads it yet).
- B. Expose core's raw stages. No mapping, but the frontend would need to know every converter's steps and
  `stage` stays an open string.

### How the per-process reader learns about new streams (decided: 1)

- **1. Short `XREAD BLOCK` with the key set rebuilt each loop (chosen).** `XREAD BLOCK 1000` over every stream
  that has a subscriber, a cursor per stream. A new subscriber catches up with `XRANGE` and joins; the reader
  picks its stream up on the next loop. One connection, one cheap call per second when idle; a new subscription
  waits at most one second for live events but misses none.
- 2. Unbounded block plus a private wake stream. No delay, but a second connection and another key for a
  second of latency nobody sees on a progress bar.
- 3. Pub/sub as a signal plus `XRANGE`. Doubles the writes and has to be added to every Lua script.

Per-client blocking reads were rejected by #50 itself.

## Design

### Stages

| `stage` | When | Extra fields |
|---|---|---|
| `queued` | from submit until `START`, again after `REQUEUE` | `queue_position` (null until the scheduler sets it); `percent` null |
| `converting` | from `START` while `run_job` runs | `percent` from `fraction`, `step` from the core's stage |
| `packaging` | the worker hashes and stores the result (`_succeed` before `SUCCEED`) | `percent` stays 100 |
| `succeeded` / `failed` / `cancelled` | terminal, same as `status` | `percent` 100 for `succeeded`, else the last value |

The core's own `start` and `done` reports map to `converting` with percent 0 and 100; every other core stage
becomes `step`. The hash `conv:{id}` gets a new `step` field; `stage` holds the public value for the three
non-terminal stages: submit writes `stage=queued`, and `REQUEUE` sets `stage=queued` and deletes `percent` and
`step` (today it deletes `stage` too). For a finished conversion the API reports `stage` = `status`.
`ProgressOut` gains `step`, its `stage` becomes an enum and its `percent` becomes nullable.
*(Builder's call: packaging has no natural fraction, so the bar holds at 100 with the stage label changing.)*

### Events

Three SSE event types; `id:` is the stream entry id.

- `snapshot`: current state as full `ConversionOut` objects. For `/v1/conversions/{id}/events`, that one
  conversion; for `/v1/events`, the same items `GET /v1/conversions` returns (the session's newest 100, every
  status), so a conversion that finished while the client was away is in it and the client needs no refetch.
- `progress`: `conversion_id`, `stage`, `step`, `percent`, `queue_position`.
- `done`: `conversion_id`, `status`, `result` (`file_id`, `href`) or `errors`, in the shapes `ConversionOut`
  already uses.

The streams hold raw fields; the API turns them into the public Pydantic event models (it adds `href` and maps
error codes as `ConversionOut` does).

When a snapshot is sent *(builder's call)*:

- **No `Last-Event-ID`:** the endpoint reads the stream's last entry id first (`XREVRANGE … COUNT 1`), then the
  hashes, sends the snapshot with that id as its `id:`, and registers with the reader from that id. Anything
  written between the two reads is replayed, never lost; a duplicate state is harmless.
- **Valid `Last-Event-ID`:** replay with `XRANGE` only, no snapshot.
- **`Last-Event-ID` older than the oldest entry left** (trimmed or expired): as with no `Last-Event-ID`.
- **Per-conversion stream on a finished conversion:** snapshot, then a `done` built from the hash, then close.
  So a late client always gets `done`, whether or not the stream still holds it.

### Who writes what

Every event goes to both `conv:{id}:events` and `session:{owner}:events`.

- **Submit** (API Lua that creates the conversion): a `queued` event.
- **Scheduler** `_SET_POSITION`: writes a `queued` event only when the position differs from the stored one.
- **`START`**: a `converting` event, percent 0.
- **Worker progress** (non-terminal): `run_job(progress=…)` gets a callback that hands each report to the event
  loop with `asyncio.run_coroutine_threadsafe`. Throttled to one write per 250 ms or 1 %; a change of `stage` or
  `step` is never throttled. Each write is a small `PROGRESS` Lua script that checks the worker still holds the
  conversion (`holds()`: status `in_progress` and `worker` is this one) and only then does the `HSET` of
  `stage`/`step`/`percent` and the two `XADD`s. A report that lands after `SUCCEED`/`FINISH`/`REQUEUE`, or comes
  from a worker that lost its lease, changes nothing, so a `progress` event never follows `done` and never
  overwrites a requeued conversion. `guarded` already keeps a failing callback from failing the conversion. The
  worker writes `packaging` the same way before storing the result.
  *(Builder's call, changed after review: the progress write was a plain `MULTI`, which could race the
  terminal script on another connection.)*
- **Terminal**: `SUCCEED`, `FINISH` and the queued branch of `CANCEL` append the `done` event inside the script,
  so the status change and the event are atomic and no finish path can skip it. `REQUEUE` appends a `queued`
  event. A running conversion's cancel reaches `done` through its worker's `FINISH`.

The scripts gain the two stream keys as `KEYS` and the session TTL as an argument; their `*_args` helpers build
them, so callers only pass what they already have.

### Stream limits and lifetime

- `conv:{id}:events`: `XADD … MAXLEN ~ 1000`; `PEXPIREAT` to the conversion's `expires_at` on every write.
- `session:{owner}:events`: `MAXLEN ~ 1000`; `EXPIRE` to the session TTL (7 days, sliding) on every write.
- A `Last-Event-ID` older than the oldest entry left (trimmed or expired) gets a `snapshot` instead of a replay
  (see [Events](#events)).

### The reader (one per API process)

- Started and stopped in `lifespan`, with its **own** Redis client whose socket timeout is above the block time.
- Holds `stream key → (cursor, subscribers)`. Loop: `XREAD BLOCK 1000 STREAMS <keys> <cursors>`, put each entry
  on every subscriber's queue, advance the cursor. A stream with no subscribers left is dropped.
- Subscribing: the endpoint first reads `XRANGE <key> (<last id> +` and sends that, then registers with its last
  sent id. A new stream's cursor starts at that id; an already followed stream keeps its cursor. Each
  subscriber drops entries whose id is not above the last id it sent, which removes duplicates at the join.
- Each subscriber has a bounded `asyncio.Queue`. When it overflows, that stream is closed; the browser reconnects
  and catches up by `Last-Event-ID`.
- Redis down: reconnect with backoff; open streams keep getting pings.

### Endpoints

Built on FastAPI's own `fastapi.sse.EventSourceResponse`; no new dependency. A new `events/` domain in
`convertly_api` (router / service / repository, like the others).

- `GET /api/v1/events`: the session stream; stays open. No session → 401 in the standard error body.
- `GET /api/v1/conversions/{id}/events`: one conversion; closes after `done`, or right after the snapshot when
  the conversion is already finished. Unknown or another session's id → 404.
- Both: `: ping` every 15 s, `retry: 3000`, `X-Accel-Buffering: no`, same session rules as every endpoint (#52);
  `EventSource` sends the cookie itself, so no extra header.

### nginx

A `location ~ ^/api/v1/(.*/)?events$` in `default.conf.template` (dev and prod use it) with
`proxy_buffering off`, `proxy_cache off`, `proxy_read_timeout 1h`, and the same proxy headers as `/api/`.

### Docs

- `redis-keys.md` §8: `conv:{id}:events` and `session:{owner}:events` become built with their final fields and
  limits; `batch:{id}:events` stays planned. §2: the `step` field on `conv:{id}`.
- `docs/openapi.json` and `schema.d.ts` regenerated.
- A note for the frontend in the endpoint descriptions: upload progress is measured in the browser.

### Tests

- Core-free unit tests: stage mapping, throttling (time and percent, stage changes pass).
- Lua on fakeredis: each script appends the right event to both streams, with limits and expiry; `_SET_POSITION`
  writes only on change; `PROGRESS` does nothing after a terminal script, after `REQUEUE` or for another worker.
- Reader: catch-up then live without duplicates, two subscribers on one stream, slow subscriber closed, unknown
  `Last-Event-ID` gets a snapshot, the reader uses one connection whatever the number of subscribers.
- Endpoints: 401 / 404, snapshot shape, single stream closes after `done`, `done` delivered to a late client.
- The in-process end-to-end test reads the SSE stream through upload → convert → done.
- Manual check in the plan: a conversion through nginx shows steady events with no buffering.

## Left to the builder

- Module layout inside `events/` and the shape of the reader class.
- Queue size per subscriber and the backoff numbers.
- Whether the throttle lives in the worker or as a small helper in core `infra`.
- How a snapshot of the session is read (index `convs:owner` plus a pipeline of `HGETALL`s is the obvious way).
