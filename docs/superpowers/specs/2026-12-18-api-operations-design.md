# API operations: metrics, monitoring, queue, JSON logs, error pages

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Approved | 2026-12-18 | 2026-12-18 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

Refs #48, #47, #45, #44. This is the Operations half of stream E in the
[API epic overview](2026-12-09-api-epic-remaining-overview.md#e-discovery-and-operations). The
Discovery half ([design](2026-12-18-api-discovery-design.md), #148) is merged; nothing here
changes its routes.

## 1. Intent

Run convertly as if Prometheus and Grafana watched it in production: an operator should see at a
glance how deep each queue is, how long jobs wait and run per converter, what fails and why, and
whether enough workers are live, and be alerted when that goes wrong. Users should see the same
queue from the outside: how busy the service is and roughly when their conversion starts. Logs
should be machine-readable and followable by request id across the API, the worker and the
scheduler. Every error body's `more_info` should point to a page that explains its code.

### Goals

- `GET /metrics` in the Prometheus text format, served by the API outside `/api/`, so nginx never
  routes it. Counters and histograms are written to Redis by the services that see the event,
  inside the Redis functions that make the state change, so a metric changes exactly when the
  state does. Gauges are read at scrape time. Every API process answers the same numbers.
- A `monitoring` compose profile, dev and prod: Prometheus, Grafana with a provisioned datasource
  and dashboard, a Redis exporter, and alert rules.
- `GET /v1/queue` (public): per queue, the waiting and running jobs, live workers, slots, recent
  average wait and run time, and the estimated wait of a job submitted now.
- `queue.estimated_start` on a waiting conversion.
- `LOG_FORMAT=text|json`; JSON lines with the request id on every line, from the API (uvicorn's
  access and error loggers included), the worker and the scheduler.
- `more_info` links to a generated error-codes page with one anchor per code.

### Non-goals

- Alertmanager and notification routing: the rules fire in Prometheus and show in Grafana; where
  alerts are sent is a deployment choice.
- HTTP request metrics per route (RED): nginx sees every request; adding a Redis write to every API
  request for it is not worth it now. A later nginx exporter can add them.
- Distributed tracing (OpenTelemetry). The request id already joins the logs.
- `result.report` (#47): separate item in the overview.
- A log shipper (Loki, Vector): JSON on stdout is what any of them reads.

## 2. Approaches

### Where metrics live

1. **`prometheus_client` per process, multiprocess mode.** The library's own answer for several
   processes, but it needs a shared directory of mmap files, and the events happen in the worker
   and scheduler containers, which share nothing with the API but Redis and the storage volume.
   Each would need its own scrape target on the internal network. Rejected.
2. **Each service exposes its own `/metrics`.** Workers have no route out and must not listen on
   anything (sandbox); scaling workers would mean service discovery in Prometheus. Rejected.
3. **Counters in Redis, written by the functions that change state; the API renders them**
   (chosen). Redis already holds every job's state and every transition already runs in one Redis
   function, so a metric written there is atomic with the transition and counted once even under
   at-least-once delivery (a redelivered `succeed` without the lease changes nothing, so it counts
   nothing). The API renders the hashes through a custom `prometheus_client` collector at scrape
   time, so every API process answers the same numbers. This is the design `redis-keys.md`
   already planned (`metrics:{name}`, written by workers, permanent).

### How to keep histograms in Redis

1. **Raw samples in a stream or sorted set.** Exact quantiles, but unbounded growth and scrape cost
   proportional to traffic. Rejected.
2. **Bucket counters in a hash** (chosen): the Prometheus histogram model. Each observation
   increments one non-cumulative bucket, the sum and nothing else (`HINCRBY`, integer
   milliseconds, so no float drift). The collector makes the buckets cumulative. Quantiles are
   computed in Prometheus with `histogram_quantile` over `rate()`, which is how a real histogram
   is used anyway. Bounded: labels × buckets fields.

### Average wait and run time for users

Prometheus has `rate()`; the API does not. Lifetime averages from the histogram sums would be
dominated by history. Instead each queue keeps an **exponentially weighted moving average** of wait
and run time, updated in the same functions (`ewma = ewma + w·(x − ewma)`, `w = 0.2`): recent,
one field each, no window to expire. `GET /v1/queue`, `estimated_start` and two gauges use it.

### `estimated_start`: computed on read or written by the scheduler

1. **On read in the API.** Fresh, but every conversion read would scan workers and streams.
2. **Written by the scheduler next to the position** (chosen). The scheduler already computes
   positions every tick (`write_positions`) and knows the capacity and in-flight count. It writes
   `estimated_start` with `set_position`, which already emits a `progress`/`queued` event when the
   position changes; the event then carries the estimate too. The estimate alone changing does not
   emit (it moves every tick and would flood the streams); the hash is always current, and the
   next position change carries the new one. Reads stay a plain hash read.

### Where the `more_info` pages live (open decision 11)

1. **The OpenAPI `ErrorCode` schema** (today): lists the values, explains none.
2. **An API route (`/api/v1/errors/{code}`)**: always the deployed version, but HTML or JSON
   served by the API for docs is a second contract to version.
3. **A generated Markdown page in the repo** (chosen): `docs/error-codes.md`, generated from the
   code (each code's status, default message and an explanation kept next to the enum in core),
   one anchor per code, checked for drift like `docs/openapi.json` (pre-commit hook and CI).
   `more_info` is `{ERROR_DOCS_URL}#{code}`; the setting defaults to the page on GitHub, and a
   self-hosted deployment can point it at its own copy. It sits next to `openapi.json` in
   `docs/` rather than in `docs/info/`, because it is generated: the docs-headers hook would
   rewrite its `Updated` date on every regeneration and fight the drift check.

### JSON logs

A formatter of our own in `convertly_core.infra.logs` (standard library only), not
`python-json-logger`: about forty lines, no dependency for core (which the published CLI ships),
and we control exactly which fields are written, which matters for log hygiene.

## 3. Design

### 3.1 Metric data in Redis

New keys, all `HASH`, permanent (a few hundred fields at most), written only inside Redis
functions except where noted. Field names join label values with `|`; label values are converter
names, queue names, statuses and error codes, all snake_case, so `|` never occurs in them.
Histogram fields end in the bucket's upper bound in milliseconds, `inf`, or `sum` (milliseconds).

| Key | Fields | Written by |
|:--|:--|:--|
| `metrics:conversions` | `{converter}\|{queue}\|{status}` → count of finished conversions | `finalize` (succeed, finish, cancel, cancel_batch) |
| `metrics:failures` | `{converter}\|{code}` → count of errors on failed conversions | `finalize` when `failed` |
| `metrics:retries` | `{converter}\|{queue}` → count of requeues | `requeue` |
| `metrics:wait` | `{converter}\|{queue}\|{le_ms\|inf\|sum}` | `start`, first attempt only |
| `metrics:run` | `{converter}\|{queue}\|{status}\|{le_ms\|inf\|sum}` | `finalize`, when the conversion had started |
| `metrics:queue` | `{queue}\|wait_ms`, `{queue}\|run_ms` → EWMA | `start` (first attempt), `finalize` (started) |
| `metrics:batches` | `created\|{kind}`, `finished\|{status}` | `create_batch`, `store_unpacking`, `end_batch` |
| `metrics:dispatched` | `{queue}` → jobs kicked into the stream | scheduler, `HINCRBY` after each dispatch (one key) |

Rules:

- Wait is `now − waiting_since` (`queued_at`, else `created_at`) at the start of attempt 1. A
  retried attempt's wait is not observed: it would count the earlier run as waiting.
- Run is `finished_at − started_at` of the last attempt, labelled with the final status. A queued
  conversion that is cancelled or fails before starting counts in `metrics:conversions` but not
  in `metrics:run`.
- Buckets (seconds): wait `0.1 0.5 1 2.5 5 10 30 60 120 300 600 1800 3600`, run
  `0.1 0.25 0.5 1 2.5 5 10 30 60 120 300 600 900`. They live in Python
  (`convertly_core.infra.metrics`) and reach Lua in the argument tree, so the collector and the
  writers can never disagree.
- The Lua helpers (`count`, `observe`, `ewma` in `common/helpers.lua`) take the metric keys as
  named nodes, per the argument-tree convention. `conv_keys` gains a `metrics` node, so every
  function that finalizes a conversion receives them without new call-site code.
- None of these functions runs under `allow-oom`; a metric write never blocks a delete-only
  function.

### 3.2 Queue state (core)

`convertly_core.infra.queues` (new) reads one queue's live state, shared by the scheduler and the
API. `_capacity` and `_in_flight` move here from the dispatcher (which keeps calling them):

- `waiting`: the sum of `LLEN pending:{queue}:{owner}` over `pending:{queue}:sessions`.
- `in_flight`: the stream group's `pending + lag` (dispatched, not finished).
- `running`: the summed length of `current_jobs` of the queue's live workers.
- `workers`, `capacity`: live workers serving it and their summed `concurrency`.
- `average_wait_ms`, `average_run_ms`: from `metrics:queue`, None before the first sample.

`estimate_wait_ms(ahead, capacity, average_run_ms)`: with `ahead` jobs in front (in flight plus
those before it in the pending lists), a job starts once `ahead − capacity + 1` of them finished;
with `capacity` slots draining at one job per `average_run_ms` each, that takes
`max(0, ahead − capacity + 1) / capacity × average_run_ms`. None when there is no live capacity
or no average yet. A job submitted now has `ahead = in_flight + waiting`; the conversion at
position `p` has `ahead = in_flight + p − 1`.

### 3.3 `/metrics`

A `metrics/` API domain: `repository.py` reads the hashes and the queue states in one go,
`service.py` turns them into metric families in a `prometheus_client` `Collector`, `router.py`
renders with `generate_latest` (OpenMetrics when the scraper asks, via `choose_encoder`). The
router is mounted on the app at `/metrics`, not on `api_router`, and `include_in_schema=False`:
it is not part of the `/api` contract.

| Metric | Type | Labels |
|:--|:--|:--|
| `convertly_conversions_total` | counter | `converter`, `queue`, `status` |
| `convertly_conversion_failures_total` | counter | `converter`, `code` |
| `convertly_conversion_retries_total` | counter | `converter`, `queue` |
| `convertly_conversion_wait_seconds` | histogram | `converter`, `queue` |
| `convertly_conversion_run_seconds` | histogram | `converter`, `queue`, `status` |
| `convertly_batches_created_total` | counter | `kind` (`files`, `zip`) |
| `convertly_batches_finished_total` | counter | `status` |
| `convertly_dispatched_total` | counter | `queue` |
| `convertly_queue_waiting` | gauge | `queue` |
| `convertly_queue_in_flight` | gauge | `queue` |
| `convertly_queue_running` | gauge | `queue` |
| `convertly_workers` | gauge | `queue` |
| `convertly_worker_slots` | gauge | `queue` |
| `convertly_queue_average_wait_seconds` | gauge | `queue` (absent before a sample) |
| `convertly_queue_average_run_seconds` | gauge | `queue` (absent before a sample) |
| `convertly_queue_estimated_wait_seconds` | gauge | `queue` (absent when unknown) |
| `convertly_batches_open` | gauge | |
| `convertly_conversions_running` | gauge | (`ZCARD convs:running`) |
| `convertly_scheduler_leader` | gauge | 1 while `scheduler:lock` is held |
| `convertly_storage_free_bytes`, `convertly_storage_min_free_bytes` | gauge | |
| `convertly_redis_up` | gauge | 0 when Redis does not answer (then only the gauges that need no Redis are sent) |
| `convertly_build_info` | gauge | `version` |

Exposure: nginx routes only `/api/` to the API and everything else to the frontend, so
`/metrics` is unreachable from outside; a test of the nginx templates checks that no `location`
passes `/metrics` to the API, and the API's rate-limit and CSRF middleware only look at `/api/`.
Prometheus scrapes `api:8000/metrics` on the `internal` network. `METRICS_ENABLED` (default true)
turns the route off (404). Scrapes of `/metrics` and `/api/v1/health` are dropped from the access
log by a filter next to the share-token mask, so a 15 s scrape does not drown the log.

### 3.4 Monitoring stack

`src/monitoring/` (new, backend CODEOWNERS):

- `prometheus/prometheus.yml`: scrape `api:8000/metrics` (job `convertly`), `redis-exporter:9121`,
  and itself, every 15 s; `rules.yml` loaded.
- `prometheus/rules.yml`: recording rules for p50/p95 wait and run per converter and the failure
  ratio, and alerts: `ConvertlyApiDown`, `ConvertlyRedisDown`, `ConvertlyNoWorkers` (a queue with
  no live worker for 2 m), `ConvertlyNoScheduler` (1 m), `ConvertlyQueueBacklog` (estimated wait
  above 10 min for 10 m), `ConvertlyHighFailureRate` (over 20 % failed for 10 m with traffic),
  `ConvertlyRedisMemoryHigh` (above 90 % of `maxmemory`, which matters with `noeviction`),
  `ConvertlyStorageLow` (free below twice `MIN_FREE_SPACE`).
- `grafana/provisioning/datasources/prometheus.yml`, `grafana/provisioning/dashboards/convertly.yml`
  and `grafana/dashboards/convertly.json`: one dashboard, "Convertly": status row (API up, Redis
  up, scheduler leader, workers per queue, free disk), queue row (waiting, in flight, running,
  slots; estimated wait), latency row (wait and run p50/p95 per converter, as heatmap-ready
  histograms), outcomes row (conversions per second by status, failures by code, retries,
  batches), Redis row (memory used against max, from the exporter).

Compose, profile `monitoring` in both files (`COMPOSE_PROFILES=monitoring` in `.env`, or
`--profile monitoring`), so the default stack is unchanged:

- `prometheus` on `internal` (to scrape) and a new `monitoring` network (for Grafana and the
  published port), retention `PROMETHEUS_RETENTION` (15 d), volume `prometheus-data`.
- `redis-exporter` on `internal` only.
- `grafana` on `monitoring`, volume `grafana-data`, admin password `GRAFANA_ADMIN_PASSWORD`
  (required in prod, `admin` in dev), anonymous viewing in dev only.
- Published on `127.0.0.1` only: Grafana `3000`, Prometheus `9090` (dev). In prod only Grafana,
  on `127.0.0.1:3000`, reached over an SSH tunnel; it is never behind the public nginx.
- Config is mounted read-only from `src/monitoring/`. Image versions are pinned and covered by the
  existing Dependabot entry for the root compose files.

A test in the API suite reads the dashboard and rule files and checks that every `convertly_*`
metric they use is one the collector exposes, so a renamed metric breaks the build, not the
dashboard. `docs/howto/monitoring.md` explains how to start, open and read it.

### 3.5 `GET /v1/queue`

A `queue/` API domain (router, service, schemas; it reads through `convertly_core.infra.queues`,
so it has no repository). Public, no session, `503` when Redis is down.

```json
{
  "queues": [
    {
      "name": "fast",
      "waiting": 12,
      "running": 2,
      "workers": 1,
      "slots": 2,
      "average_wait_seconds": 3.2,
      "average_run_seconds": 1.4,
      "estimated_wait_seconds": 8.4
    }
  ]
}
```

Averages and the estimate are null while unknown. No `ETag`: it changes every second.

### 3.6 `queue.estimated_start`

`QueueOut` gains `estimated_start: datetime | null`. The scheduler's `write_positions` reads the
queue state once per tick and passes each position's estimate (epoch ms) to `set_position`, which
stores `conv:{id}.estimated_start` and, when the position changed, adds it to the event. `start`
and `finalize` delete it with `queue_position`. `ConversionRecord` gains `estimated_start`; the
`progress` event schema gains the optional field. Null while unplaced, when no worker serves the
queue, or before the first run-time sample.

### 3.7 Structured logs

- `LOG_FORMAT: Literal["text", "json"] = "text"` in `Settings` (`.env.example`); prod compose sets
  `json` for api, worker and scheduler.
- `convertly_core.infra.logs`: `JsonFormatter` writes one object per line: `time` (ISO 8601 UTC,
  ms), `level`, `logger`, `message`, `service` (`api`, `worker`, `scheduler`), `request_id`
  (null outside a request), `conversion_id` (a new context variable the worker sets for a job and
  the scheduler while it dispatches one), `exc_info` (the formatted traceback) when present. For
  `uvicorn.access` it adds `http` with `client`, `method`, `path`, `version` and `status`, taken
  from the record's arguments after the share-token mask ran. `configure_logging(level, fmt=...,
  service=...)` installs it.
- API: `run()` configures the root logger and starts uvicorn with `log_config=None`, so uvicorn's
  loggers propagate to the root and use the same format. Worker: taskiq configures logging in the
  worker process, so the broker's `WORKER_STARTUP` handler calls `configure_logging` again in that
  process. Scheduler: `main` passes the format. The scheduler sets the conversion's own request id
  while it dispatches it, so the dispatch line joins the API and worker lines of that request.
- Hygiene: the JSON formatter writes the same message text as the text format plus fixed fields
  only, never record attributes by wildcard. `test_log_hygiene.py` runs in both formats.
  `privacy.md` lists the JSON fields.

### 3.8 Error pages

- `convertly_core.errors.ERROR_DOCS: dict[str, str]` explains each `ErrorCode`, `BatchErrorCode`
  and `UnpackErrorCode` value in a sentence or two; a test checks every value has one.
- `python -m convertly_api.export_error_codes` writes `docs/error-codes.md`: a short intro, one
  `###` section per code (anchor = the code) with its HTTP status and default message (from the
  `ApiError` subclasses) and the explanation, then the batch and unpack codes. The pre-commit
  hook that regenerates the OpenAPI schema also runs it; `make api-types` too; CI's
  `[Shared] OpenAPI schema up to date` job checks both are current.
- `ERROR_DOCS_URL` (default
  `https://github.com/LilConsul/convertly/blob/master/docs/error-codes.md`) in `Settings`;
  `error_out` sets `more_info = f"{ERROR_DOCS_URL}#{code}"`. The schema example shows the default.
- nginx's 429 body takes the same link from `ERROR_DOCS_URL` (template variable, default the
  same), with `#rate_limited`.

### 3.9 Docs to update

`docs/info/redis-keys.md` (the `metrics:*` keys built, `conv:{id}.estimated_start`),
`docs/info/privacy.md` (JSON log fields), `src/backend/AGENTS.md` (domains `metrics/`, `queue/`,
`/metrics` outside `/api`, JSON logs, `ERROR_DOCS`), root `AGENTS.md` (monitoring profile, layout),
`.env.example`, `docs/howto/monitoring.md` (new), `docs/howto/development.md` if it lists
services.

## 4. Delivery

Two PRs, each with its own plan:

1. **Metrics and queue** (#48, #47): §3.1–3.6, plan `2026-12-18-api-operations-metrics.md`.
2. **Logs and error pages** (#45): §3.7–3.8, plan `2026-12-18-api-operations-logs.md`, branched
   from master after the first merges or stacked on it.

## 5. Calls made

- Wait is observed for the first attempt only; run time for the last attempt, every final status.
- EWMA weight 0.2 for the user-facing averages; histograms for Prometheus.
- The estimate is written by the scheduler and emitted only with a position change.
- `/metrics` has no auth: network isolation (nginx never routes it, the API port is not published)
  plus `METRICS_ENABLED`.
- No per-route HTTP metrics; no nginx exporter yet.
- Failures counted per error code of a failed conversion; a batch item rejected at planning never
  becomes a running conversion and is not counted.
- Error page at `docs/error-codes.md` (generated) instead of `docs/info/`; link via `ERROR_DOCS_URL`.
- Own JSON formatter, no new dependency.
- Grafana and Prometheus bind to `127.0.0.1` only; prod publishes Grafana alone.
