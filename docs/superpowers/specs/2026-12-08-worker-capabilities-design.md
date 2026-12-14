# Worker-reported converters: design

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-10 | 2026-12-10 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

## Why

The API answers `GET /api/v1/formats` and validates `POST /api/v1/conversions` against the converters
that can run **inside the API process** (`registry.supported()` and `_check_requirements` check
`requires` locally). The API image is minimal; system tools (ffmpeg, LibreOffice, ...) live only in the
worker image. Today nothing breaks because the one converter (`image`, Pillow) happens to be installed
everywhere through `convertly-core[all]`. The first converter that needs a worker-only tool would be
hidden from `/formats` and rejected with `501 missing_tool`, though a worker could run it.

A second problem shows up with it: the API picks the queue from the converter's `queue` and the input
size only. If a tool exists only in the `slow` image, a small file goes to `fast`, and a fast worker
fails the job with `MissingToolError`.

## Goals

- `/formats` lists the conversions that at least one **live worker** can run.
- Submit accepts a conversion when a live worker can run it, and routes it to a queue whose live workers
  can run it.
- Cheap: no measurable load on the heartbeat or Redis.

## Non-goals

- Changing the CLI: it converts locally and keeps checking requirements locally.
- Workers running a different `convertly-core` than the API (we deploy one repo at a time).
- Publishing option schemas or reasons for unavailable converters from workers.

## Anti-goals

- `/formats` showing a conversion that no live worker can run.
- A job queued where no worker can run it.

## Approaches

1. **Converter names in the heartbeat (picked).** `worker:{id}` gets a `converters` field with the
   names of the converters available on that worker. The API expands names into format pairs with its
   own registry. Tens of bytes per beat; a dead worker's converters vanish with its key; no new keys.
2. Hash in the heartbeat, list in `caps:{hash}`: only pays off for heavy payloads (pairs, schemas);
   for names it adds a key, TTL handling and an API cache for nothing.
3. Shared set per queue (`caps:queue:{queue}`): entries never leave when the last worker with a tool
   dies or is rolled back; fixing that needs TTLs and rebuilds.

Queue routing: **take capabilities into account** (picked) over "converters with system tools must
declare `queue = "slow"`" (discipline, breaks silently) and "install every tool in both images" (heavy
fast image, defeats the split).

## Design

**Worker.** Each beat writes `converters` into `worker:{id}`: a JSON list (like `current_jobs`) of the
names of registered converters whose requirements are met on this worker. Computed once at startup
(requirement checks are cached for the process anyway).

**API: reading capabilities.** One repository function scans `worker:*` (as readiness already does) and
reads `queues` and `converters` from each, giving `{queue: set of converter names}`. Unknown names
(a newer worker during a rollout) are ignored. A queue with a live worker that publishes no readable
`converters` (an older worker during a rollout) is *unknown* (`None`): it may run anything. A queue with
no live worker is missing from the map and is unknown too.

**`GET /formats`.** The union over all queues, expanded through the registry into
`{source, target, converter}` rows, sorted as today. No live workers → empty list. *(My call: an empty
list is the honest answer; `/ready` already reports 503 then.)*

**Submit.**
- Pair and options are still validated with the core registry, but **without** the local requirement
  check. `validate_conversion` gets a way to skip it (for example a `check_requirements=False`
  argument, default `True` so the CLI is unchanged). *(Exact shape left to the builder.)*
- Queue: start from today's `_queue` (converter `queue`, then `slow_queue_min_size`).
  - a live worker on that queue lists the converter → that queue;
  - otherwise a live worker on the other queue lists it → the other queue;
  - otherwise a queue whose workers are unknown (none live, as while they restart, or an older worker
    without `converters`), the preferred one first → the job waits there; *(a deploy should not turn
    submits into errors)*
  - otherwise (both queues have live workers that list their converters, and none lists this one)
    → `501 missing_tool`, "No worker can run <converter> right now."

**Docs.** `docs/info/redis-keys.md`: the `converters` field of `worker:{id}`. Any place that says the API
checks requirements locally (`core-architecture.md`, backend `AGENTS.md`) is updated in the same PR.

**Tests.**
- Worker: the heartbeat writes `converters`.
- API with fakeredis: `/formats` reflects workers' `converters`, including a converter whose requirement
  is missing in the API process (monkeypatched); empty with no workers.
- Submit routing: preferred queue, fallback to the other queue, no workers → accepted, one queue's
  workers restarting or older → that queue, workers of both queues lacking the converter → 501.

## Left to the builder

- How `validate_conversion` skips the requirement check.
- Where the capability lookup lives in `convertly_api` (a `system` repository function is the natural
  spot, shared by `conversions`).
- Whether submit reads capabilities per request or caches them for a few seconds (per request is fine
  at current scale).
