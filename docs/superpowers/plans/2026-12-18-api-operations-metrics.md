# API operations: metrics and queue implementation plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Approved | 2026-12-18 | 2026-12-18 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prometheus `/metrics` from Redis-held counters and histograms, a monitoring compose profile, `GET /v1/queue` and `queue.estimated_start`.

**Architecture:** The Redis functions that change a conversion's state also bump `metrics:*` hashes (counters, bucket histograms, per-queue EWMA), so metrics are atomic with state. `convertly_core.infra.queues` reads live queue state for both the scheduler (dispatch, estimates) and the API. The API's `metrics/` domain renders everything through a custom `prometheus_client` collector at `/metrics`, outside `/api`.

**Tech Stack:** Python 3.14, Redis Functions (Lua), FastAPI, prometheus-client 0.26.0, fakeredis, Prometheus, Grafana, redis_exporter.

**Spec:** `docs/superpowers/specs/2026-12-18-api-operations-design.md` (§3.1–3.6)

## Global Constraints

- Backend commands from `src/backend` with `uv run ...`; follow `src/backend/AGENTS.md` (argument trees with `pack`/`Key`, Lua never reads `KEYS[n]`/`ARGV[n]`, helpers declared once, router/service/repository layers, settings imported, never `Depends`).
- Metric field names join label values with `|`; histogram fields end in the bucket bound in ms, `inf` or `sum`; times are integer ms.
- Buckets (s): wait `0.1 0.5 1 2.5 5 10 30 60 120 300 600 1800 3600`; run `0.1 0.25 0.5 1 2.5 5 10 30 60 120 300 600 900`. EWMA weight `0.2`.
- Metric names exactly as the spec's §3.3 table.
- New settings in `convertly_core.settings` and `.env.example`: `METRICS_ENABLED=true`, `GRAFANA_ADMIN_PASSWORD`, `PROMETHEUS_RETENTION` (compose only).
- Commits: Conventional Commits, body `Refs #48 #47 #44`; never `--no-verify`.

## Review Focus

- A redelivered `succeed`/`finish` without the lease must not count twice: Task 2 test.
- A conversion cancelled while queued counts in `conversions_total` but has no run sample: Task 2 test.
- A retried conversion's second start does not add a wait sample: Task 2 test.
- `/metrics` with Redis down answers 200 with `convertly_redis_up 0`, not 500/503: Task 4 test.
- No live workers: `estimated_start` and `estimated_wait_seconds` are null, never a division by zero: Task 3 test.

---

### Task 1: Metric definitions and Lua helpers

**Files:**
- Create: `core/convertly_core/infra/metrics.py`
- Modify: `core/convertly_core/infra/keys.py` (`metrics(name: str) -> str` = `metrics:{name}`), `core/convertly_core/infra/functions/lua/common/helpers.lua`
- Test: `core/tests/infra/test_metrics.py`

**Interfaces:**
- Produces: `WAIT_BUCKETS_MS: tuple[int, ...]`, `RUN_BUCKETS_MS`, `EWMA_WEIGHT = 0.2`, `MetricName` (StrEnum: `conversions`, `failures`, `retries`, `wait`, `run`, `queue`, `batches`, `dispatched`), `metrics_node() -> dict[str, object]` (keys of every metric hash as `Key` plus `wait_buckets`, `run_buckets` as string lists and `weight`), `field(*labels: str) -> str`, `split_field(field: str) -> list[str]`.
- Lua helpers: `count(key, field)`, `observe(key, prefix, buckets, ms)` (HINCRBY the first bucket `>= ms` or `inf`, plus `sum`), `ewma(key, field, ms, weight)`.

- [ ] Test `field("png", "fast") == "png|fast"`, `split_field` round-trips; buckets strictly increasing; `metrics_node()` keys equal `metrics:<name>` for every `MetricName`.
- [ ] Implement; helpers in `common/helpers.lua` with a comment block like the others.
- [ ] `uv run pytest core/tests/infra -n 0` green; commit `feat(be): add metric keys and redis helpers`.

### Task 2: Write metrics in the conversion and batch functions

**Files:**
- Modify: `lua/conversions/helpers.lua` (`finalize`), `start.lua`, `requeue.lua`, `set_position.lua`; `lua/batches/create_batch.lua`, `store_unpacking.lua`, the `end_batch` helper; `core/convertly_core/infra/functions/conversions.py` (`conv_keys` → adds `"metrics": metrics_node()`, return type `dict[str, object]`; `start_args`, `requeue_args` add `metrics`; `set_position_args(..., estimated_start: int | None)`), batch arg builders; `ConversionRecord.estimated_start: int | None`.
- Test: `core/tests/infra/functions/test_metrics_functions.py` (fakeredis, existing fixtures)

**Interfaces:**
- `finalize` HMGETs `converter`, `queue`, `started_at`; counts `conversions`; on `failed` decodes `errors` (cjson) and counts each code in `failures`; with `started_at` observes `run` (labels converter|queue|status) and EWMA `{queue}|run_ms`; HDELs `estimated_start`.
- `start` attempt 1: wait = now − (`queued_at` or `created_at`), observes `wait`, EWMA `{queue}|wait_ms`; HDELs `estimated_start`.
- `requeue` counts `retries` `converter|queue`.
- `set_position` stores `estimated_start` (or HDELs when `""`) and adds it to the event when the position changed.
- Batches: `created|files`, `created|zip`, `finished|{status}`.

- [ ] Tests: succeed → `metrics:conversions` `c|fast|succeeded == 1`, `metrics:run` has one bucket + `sum`; second SUCCEED without the lease leaves counts at 1; FINISH failed with code `timeout` → `metrics:failures` `c|timeout == 1`; CANCEL queued → conversions `cancelled` 1, `metrics:run` empty; START attempt 1 then REQUEUE then START attempt 2 → one wait sample, `retries` 1; `metrics:queue` `fast|run_ms` after samples 1000 then 2000 equals 1200; `set_position` with estimate stores and emits it; batch create/finish counters.
- [ ] Implement; update `integration_tests/test_functions.py` if it lists keys.
- [ ] `uv run pytest core integration_tests -n 0` green; commit `feat(be): count conversions in the redis functions`.

### Task 3: Queue state in core; scheduler estimates and dispatch counter

**Files:**
- Create: `core/convertly_core/infra/queues.py`
- Modify: `scheduler/convertly_scheduler/dispatcher.py` (use `queues.capacity`, `queues.in_flight`; `write_positions` passes estimates; `dispatch` HINCRBYs `metrics:dispatched`)
- Test: `core/tests/infra/test_queues.py`, `scheduler/tests/test_dispatcher.py`

**Interfaces:**
- `QUEUES = ("fast", "slow")`, `WORKERS_GROUP = "workers"`.
- `@dataclass(frozen=True, slots=True) QueueState(name, waiting, in_flight, running, workers, capacity, average_wait_ms: float | None, average_run_ms: float | None)` with property `estimated_wait_ms -> float | None` (for a new job).
- `async capacity(redis, queue) -> int`, `async in_flight(redis, queue) -> int`, `async read_queue(redis, queue) -> QueueState`, `estimate_wait_ms(ahead: int, capacity: int, average_run_ms: float | None) -> float | None` = `max(0, ahead - capacity + 1) / capacity * average_run_ms`, None when capacity 0 or no average.

- [ ] Tests: `estimate_wait_ms(5, 2, 1000) == 2000`, `(1, 2, 1000) == 0`, `(5, 0, 1000) is None`, `(5, 2, None) is None`; `read_queue` over fakeredis with two sessions' pending lists, a worker hash (`queue`, `concurrency`, `current_jobs`) and `metrics:queue` fields; `write_positions` stores `estimated_start` ≈ now + estimate, and none when no worker; `dispatch` bumps `metrics:dispatched`.
- [ ] Implement; existing dispatcher tests stay green.
- [ ] Commit `feat(be): estimate queue start times in the scheduler`.

### Task 4: `/metrics` in the API

**Files:**
- Create: `api/convertly_api/metrics/{__init__,repository,service,router}.py`
- Modify: `api/convertly_api/main.py` (include the metrics router on the app), `core/convertly_core/settings.py` + `.env.example` (`metrics_enabled: bool = True`), `api/convertly_api/common/logfilter.py` (drop access lines for `/metrics` and `/api/v1/health`)
- Test: `api/tests/metrics/test_metrics.py`

**Interfaces:**
- `repository.read_snapshot(redis) -> MetricsSnapshot` (hashes by `MetricName`, `list[QueueState]`, `batches_open`, `running`, `leader: bool`); raises `RedisError` on failure.
- `service.MetricsCollector(snapshot | None, free_bytes: int | None)` implements `collect()`; `service.render(redis, storage, accept: str | None) -> tuple[bytes, str]`.
- Route `GET /metrics`, `include_in_schema=False`, 404 when `settings.metrics_enabled` is false.

- [ ] Tests: after seeding hashes, the body contains `convertly_conversions_total{converter="c",queue="fast",status="succeeded"} 1.0`, cumulative histogram buckets (`le="0.5"` ≤ `le="1.0"` ≤ `le="+Inf"`) and `_sum` in seconds; gauges per queue; `convertly_redis_up 1.0`; Redis down → 200 and `convertly_redis_up 0.0`; `METRICS_ENABLED=false` → 404; `/metrics` absent from `/api/openapi.json`; access filter drops `/metrics` lines.
- [ ] Implement with `prometheus_client.core` metric families and a fresh `CollectorRegistry(auto_describe=False)` per scrape.
- [ ] Commit `feat(be): expose prometheus metrics outside the api`.

### Task 5: `GET /v1/queue` and `queue.estimated_start`

**Files:**
- Create: `api/convertly_api/queue/{__init__,router,service,schemas}.py`
- Modify: `api/convertly_api/router.py`, `conversions/schemas.py` (`QueueOut.estimated_start: datetime | None`), events schemas (optional `estimated_start` on queued progress), `api/tests/test_openapi.py` (`OPERATION_IDS` gains `queue`)
- Test: `api/tests/queue/test_queue.py`, conversions read test

**Interfaces:**
- `QueueStateOut(name, waiting, running, workers, slots, average_wait_seconds, average_run_seconds, estimated_wait_seconds)`, `QueuesOut(queues: list[QueueStateOut])`; route `queue`, public, `503` on Redis down.

- [ ] Tests: values from seeded Redis; nulls before samples and with no workers; `GET /conversions/{id}` shows `estimated_start` as a datetime once the hash has it.
- [ ] `make api-types` from the repo root; commit `feat(shared): add the queue route and estimated start`.

### Task 6: Monitoring stack and docs

**Files:**
- Create: `src/monitoring/prometheus/{prometheus.yml,rules.yml}`, `src/monitoring/grafana/provisioning/datasources/prometheus.yml`, `src/monitoring/grafana/provisioning/dashboards/convertly.yml`, `src/monitoring/grafana/dashboards/convertly.json`, `docs/howto/monitoring.md`, `api/tests/metrics/test_monitoring_files.py`, nginx guard test if a test home exists
- Modify: `docker-compose.yml`, `docker-compose.prod.yml` (profile `monitoring`, network `monitoring`, volumes), `.env.example`, `.github/CODEOWNERS`, `docs/info/redis-keys.md`, `src/backend/AGENTS.md`, `AGENTS.md`

- [ ] Test: every `convertly_[a-z_]+` in the dashboard and rules (minus `_bucket/_sum/_count` suffixes and recording-rule names prefixed `convertly:`) is a name the collector emits; dashboard JSON parses.
- [ ] `docker compose --profile monitoring config` validates both files (prod with dummy env).
- [ ] `make check` green; commit `feat: add the prometheus and grafana monitoring profile`; open PR.
