# API discovery: format filters, converters, readiness per queue, limits

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-18 | 2026-12-18 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

Refs #45, #44. This is the Discovery half of stream E in the
[API epic overview](2026-12-09-api-epic-remaining-overview.md#e-discovery-and-operations). The
Operations half (`/metrics`, `GET /v1/queue`, `estimated_start`, JSON logs, `more_info` pages) is a
separate design that builds on this one once it is merged; nothing here touches it.

## 1. Intent

Clients (the browser frontend, the CLI's future `--remote`, scripts) should be able to find out
what this deployment can do and whether it can take work, without uploading anything first:

- which conversions exist, narrowed the way the CLI's `convertly formats --from/--to/--group/--converter`
  narrows them, so the API and the CLI answer the same question the same way;
- each converter on its own, with its raw options JSON schema, so a form can be generated from it
  (the frontend does not use it yet; `/formats` keeps its flattened `OptionInfo`);
- whether the service is really ready: a live worker on **each** queue and enough free disk, not just
  "some worker somewhere";
- every limit a client can check before it sends a file.

### Goals

- `GET /v1/formats?source=&target=&group=&converter=`, with the selection logic in `core` and shared
  with the CLI.
- `GET /v1/converters` and `GET /v1/converters/{name}`.
- `GET /v1/ready`: Redis, writable storage, free disk against `MIN_FREE_SPACE`, and at least one live
  worker per queue (`fast` and `slow`); otherwise `503` + `Retry-After`.
- `GET /v1/limits` gains the conversion and queue timeouts, `max_input_size`, `max_image_pixels` and
  the rate limits per minute (null when rate limiting is off).
- `ETag` + `Cache-Control: no-cache` on the discovery reads, `304` on `If-None-Match`.

### Non-goals

- Max pages and max media duration in `/limits`: no converter reads PDFs or media yet. They come with
  the PDF and ffmpeg converters (#26, #33, #34). No placeholder fields are added now.
- A `workers` ZSET replacing the `worker:*` SCAN (#44, item 2): follow-up, see §6.
- Anything of the Operations half.
- Frontend changes: the new fields and routes are additive, and the frontend keeps using `/formats`
  as it does today.

### Anti-goals

- The API and the CLI disagreeing about what `--group image` or `?group=image` selects.
- A breaking change to an existing route. Every change here adds fields, parameters or routes; the
  existing `operationId`s (`formats`, `ready`, `limits`) stay as they are, because the generated
  frontend types use them.
- Leaking internals: `/ready` reports booleans and worker counts, never the free bytes or paths.

### Already done elsewhere (no change to the issues)

- #47's `result.report` is built: it sits top-level on the conversion as `report` (set by `SUCCEED`).
- #45's "`/limits` gains batch size and quotas" is done: `session_storage_quota`,
  `max_active_conversions`, `max_batch_items`, `max_batch_bytes`, `max_zip_uncompressed_size`,
  `max_zip_ratio` and `max_open_batches` are reported today.

## 2. Constraints

- Domain layout router / service / repository / schemas (`src/backend/AGENTS.md`). Routers are HTTP
  only; settings are imported (`from convertly_core.settings import settings`), never injected.
- `operationId` = the route function's name (`2026-12-10-browser-flow-contract-design.md`), checked by
  `OPERATION_IDS` in `api/tests/test_openapi.py`.
- Every operation documents `400`; every path-parameter operation documents `404`
  (`test_openapi.py`). Every model field has `examples` (`test_models_have_examples`).
- Errors use the one error body. Unknown filter values are `400 invalid_field` with
  `target = {type: "parameter", name: "<param>"}`; an unknown converter is `404 not_found`.
- `catalog_schemas.py` models are the public catalog shape shared with `convertly formats --json`:
  they do not change here.
- Public reads never need or set a session.
- No new Redis keys; `docs/info/redis-keys.md` only gains the new readers of `worker:{id}`.

## 3. Approaches

### Where the filter logic lives

- **Core function over the catalog (chosen).** `convertly_core.framework.catalog.filter_catalog(cat,
  CatalogFilter)` resolves the four values (format names and aliases, category keys, converter names)
  and returns a filtered `Catalog`, or raises `CatalogFilterError` listing every unknown value with
  close suggestions. The CLI's `from_flags` and the API's `/formats` both call it. One definition of
  each filter, as the overview asked.
- *Reimplement in the API.* Small, but the two would drift (aliases, case, what `target` keeps).
- *Make the CLI call the API's code.* Impossible: the CLI never imports `api`.

### Converter routes

- **A new `converters/` domain (chosen)** with router, service and schemas (no repository: the only
  Redis read is core's `worker_converters`). It keeps `system/` about the service itself.
- *Add them to `system/`.* Fewer files, but `system/` would mix service health with catalog lookups.

### Readiness per queue

- **Reuse the `worker:*` SCAN, grouped by the `queue` field (chosen).** `system/repository.py`
  already scans; it now returns `{queue: live workers}`. Small, no new key, no worker or scheduler
  change.
- *A `workers` ZSET (#44, item 2).* Faster than SCAN on a big keyspace, but it needs the worker's
  heartbeat to `ZADD`, pruning of dead members, and four readers moved over (API readiness,
  `worker_converters`, the dispatcher, the library cleanup). That is a change of its own: §6.

### Caching the discovery reads

- **`ETag` from the response body + `Cache-Control: no-cache` (chosen).** The body depends on live
  workers (`available`), so it cannot be cached for a fixed time, but it rarely changes: a client
  revalidates and usually gets an empty `304`.
- *`max-age`.* A worker that starts or dies would be reported late.
- *No caching.* Simplest, but `/formats` is the largest public read and every page load fetches it.

## 4. Design

### 4.1 Core: `filter_catalog`

In `convertly_core/framework/catalog.py`:

```python
@dataclass(frozen=True, slots=True)
class CatalogFilter:
    source: str | None = None     # a format name or alias
    target: str | None = None     # a format name or alias
    group: str | None = None      # a category key
    converter: str | None = None  # a converter name

@dataclass(frozen=True, slots=True)
class FilterProblem:
    field: Literal["source", "target", "group", "converter"]
    value: str                    # as given
    suggestions: tuple[str, ...]  # close names, best first

class CatalogFilterError(ValueError):
    problems: tuple[FilterProblem, ...]

def filter_catalog(cat: Catalog, f: CatalogFilter) -> Catalog: ...
```

- Values are trimmed and lowercased. `source`/`target` accept what `resolve` takes as a format
  (canonical names and aliases; not extensions or MIME types, like the CLI's flags); suggestions from
  `suggest_format`. `group` must be a key of `CATEGORIES`; `converter` a converter in `cat.converters`;
  suggestions from `difflib.get_close_matches(..., n=3, cutoff=0.6)`, as the CLI does today.
- Every unknown value is collected before raising, so one bad request reports all of them.
- Semantics (the CLI's today, AND across filters):
  - `source`: only that row;
  - `target`: rows with a target of that format; the rows keep all their targets;
  - `group`: rows of that category;
  - `converter`: each row's targets cut to that converter's; rows left empty dropped.
- The result keeps every category. Its `converters` are those used by a remaining target (so with no
  filter, every converter; with `converter=x`, only `x`). An empty result is a valid answer, not an
  error.
- The CLI's `from_flags` calls it, maps a problem's field to its flag (`--from`, `--to`, `--group`,
  `--converter`) and keeps its messages, its "No conversions ..." line and showing options only for
  `--converter`. Its output and tests do not change.

### 4.2 `GET /v1/formats`

Four optional string query parameters `source`, `target`, `group`, `converter`, each documented with
an example. The service builds the catalog with live-worker availability as today, then
`filter_catalog`. A `CatalogFilterError` becomes `400 invalid_field` with one error entry per problem:
`target = {type: "parameter", name: "source"}` and a message like
``"Unknown format `pgn` in `source`. Did you mean: png?"``. A new `UnknownFilterValueHttpError`
(subclass of `InvalidFieldHttpError`) carries the entries. The response model stays `FormatsOut`.

The availability function (a converter is available when a queue's workers are unknown or list it)
moves from `system/service.py` to core as `convertly_core.infra.items.availability(capable)`, so
`/formats` and `/converters` decide it the same way, with the same `reason` text
(`NO_WORKER_REASON`).

### 4.3 `GET /v1/converters` and `GET /v1/converters/{name}`

`converters/` domain: `router.py`, `service.py`, `schemas.py`, tag `converters`.

```
GET /api/v1/converters          -> ConvertersOut   operationId list_converters
GET /api/v1/converters/{name}   -> ConverterDetailOut   operationId get_converter
```

`ConverterOut` (an item of the list):

| Field | Type | From |
|---|---|---|
| `name` | str | `cls.name` |
| `label` | str | `cls.display_label()` |
| `categories` | list[str] | categories of its sources, in `CATEGORIES` order (as `ConverterInfo`) |
| `sources` | list[str] | `sorted(cls.sources)` |
| `targets` | list[str] | `sorted(cls.targets)` |
| `queue` | `"fast" \| "slow"` | `cls.queue`: the queue it prefers |
| `available` | bool | live workers, as `/formats` |
| `reason` | str \| null | why not, as `/formats` |
| `href` | str | `/api/v1/converters/{name}` |

`ConvertersOut = {converters: list[ConverterOut]}`, in registration order (the order of `/formats`).
No pagination: the list is the registry (a handful of entries), like `/formats`.

`ConverterDetailOut` = `ConverterOut` + `options_schema: dict[str, JsonValue]`, the converter's raw
JSON schema as `registry.describe(name)` gives it (`model_json_schema(by_alias=False)`), including the
`choice_labels` and `targets` (`only_for`) extension keys. The name is matched exactly (keys are
lowercase); an unknown name is `404 not_found` (`NotFoundHttpError("Converter")`).

Redis down: `503 service_unavailable`, as `/formats`.

### 4.4 `GET /v1/ready`

Checks, all reported together:

| Check | Problem message |
|---|---|
| Redis answers `PING` | `Redis is not reachable.` |
| Storage writable (probe file, as today) | `Storage is not writable.` |
| `storage.free_space() >= settings.min_free_space` (an `OSError` counts as failed) | `Storage is almost full.` |
| A live `worker:{id}` with `queue = fast` | `No worker is live on the fast queue.` |
| A live `worker:{id}` with `queue = slow` | `No worker is live on the slow queue.` |

Any problem: `503 service_unavailable` + `Retry-After` (as today), one error entry per problem, logged
at `warning`. The queues are `fast` and `slow` (a constant next to the readiness code; the worker's
`WORKER_QUEUE` has the same two values).

`ReadyOut` gains, without dropping anything:

- `disk: bool`: free space is at least `MIN_FREE_SPACE`;
- `queues: dict[str, int]`: live workers per queue, both queues always present (`{"fast": 1, "slow": 0}`).

`workers` stays the total. `system/repository.live_workers` becomes `live_workers_by_queue(redis) ->
dict[str, int]` (SCAN `worker:*`, `HGET queue`, skip a key expired since SCAN, errors give `{}`).

### 4.5 `GET /v1/limits`

New fields on `LimitsOut`:

| Field | Type | From | Meaning |
|---|---|---|---|
| `max_input_size` | int | `settings.core.max_input_size` | Largest input a converter accepts, in bytes (also covers files unpacked from a zip) |
| `max_image_pixels` | int | `settings.core.max_image_pixels` | Most pixels an image may have |
| `conversion_timeout_seconds` | float | `settings.conversion_timeout_seconds` | Longest one conversion may run |
| `queue_timeout_seconds` | float | `settings.queue_timeout_seconds` | Longest a conversion may wait before it fails with `timeout` |
| `rate_limits` | `RateLimitsOut \| null` | `settings.rate_limit_*_per_minute`, null when `RATE_LIMITS_ENABLED=false` | Requests per minute |

`RateLimitsOut = {session, upload, write, read}`, each an int: requests per minute for one session;
one IP gets twice that; `session` (creating sessions) counts per IP only. The descriptions say so.

### 4.6 Caching

A helper in `api/common/http.py`, `revalidated(request, model) -> Response`: serializes the model
(`model_dump_json()`), takes `ETag = '"' + sha256(body)[:32] + '"'`, and answers `304` with no body
when `If-None-Match` matches (`etag_matches`), else `200` with the JSON body. Both carry `ETag` and
`Cache-Control: no-cache`. Used by `formats`, `limits`, `list_converters` and `get_converter` (not
`ready` or `health`, which must always be fresh). Those routes declare `response_model=` and
document the `304` and the `If-None-Match` header (shared pieces in `common/openapi.py`).

### 4.7 Docs and contract

- `docs/openapi.json` and `src/frontend/src/lib/api/schema.d.ts` regenerated (`make api-types`).
- `src/backend/AGENTS.md`: the `converters/` domain in the domain list, `revalidated` in
  `common/http.py`, `filter_catalog` as a shared lookup.
- No new settings, so `.env.example` does not change.

## 5. Calls

Minor points settled without asking (a reviewer read the design as its builder first), marked so
they can be checked:

- **Call:** the existing `operationId`s stay (`formats`, `ready`, `limits`); new ones are
  `list_converters` and `get_converter`, matching `list_batches` / `get_batch`.
- **Call:** filters are single-valued (`?group=image`), not repeatable, matching the CLI's flags.
- **Call:** `target` keeps a row's other targets, as the CLI does; only `converter` trims targets.
- **Call:** `source`/`target` accept names and aliases, not extensions or MIME types (as the CLI's
  `--from`/`--to`).
- **Call:** all unknown filter values are reported in one `400`, one entry each.
- **Call:** `/converters` is not paginated and returns `{converters: [...]}`.
- **Call:** the detail carries the raw schema only (`options_schema`); flattened options stay on
  `/formats`.
- **Call:** `/ready` reports `disk` as a boolean, never free bytes.
- **Call:** the CLI reports only the first problem, in its flag order (`--from`, `--to`, `--group`,
  `--converter`), with today's message; the API reports them all.
- **Call:** the CLI keeps taking the `--converter` options table from the unfiltered catalog, so a
  filter that leaves no rows still shows that converter's options, as today.
- **Call:** `/ready` requires a slow worker even though a submit still queues without one: #45 asks
  for a worker per queue, and no compose healthcheck probes `/ready` (they use `/health`).
- **Call:** `ETag` is a strong tag over the serialized body; nginx's gzip may weaken it, which
  `etag_matches` already accepts.

## 6. Follow-ups

- **`workers` ZSET** (#44, item 2): the worker's heartbeat `ZADD`s `workers` (score = beat time), the
  readers take `ZRANGEBYSCORE` over the last three heartbeats and prune older members, replacing the
  four SCANs of `worker:*`. Worth it once the keyspace is large; today SCAN is a few round trips.
  `/ready` now also does one `HGET queue` per live worker after the SCAN, which the ZSET (or a
  pipeline) would remove.
- `/limits` gains max pages and max media duration with the PDF and ffmpeg converters (#26, #33, #34).
