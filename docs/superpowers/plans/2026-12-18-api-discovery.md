# API discovery implementation plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Approved | 2026-12-18 | 2026-12-18 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/formats` filters, `/converters` routes, `/ready` per queue plus free disk, more `/limits`, and `ETag` revalidation on the discovery reads.

**Architecture:** The catalog filter lives in core (`filter_catalog`) and both the CLI's `formats` flags and the API's `/formats` call it. A new `converters/` API domain lists converters from the registry with live-worker availability (core's `availability`). `/ready` groups the existing `worker:*` SCAN by queue and checks `Storage.free_space()`. A `revalidated` helper answers `ETag`/`304`.

**Tech Stack:** Python 3.14, FastAPI, Pydantic v2, fakeredis, pytest, Click (CLI).

**Spec:** `docs/superpowers/specs/2026-12-18-api-discovery-design.md`

## Global Constraints

- Run backend commands from `src/backend` with `uv run ...` (`uv run pytest <path> -n 0` while iterating).
- Follow `src/backend/AGENTS.md`: router HTTP only, logic in service, Redis only in repository; `from convertly_core.settings import settings`, never `Depends`; errors are `...HttpError` subclasses; statuses are `HTTPStatus` members; every model field has `Field(description=..., examples=[...])`.
- `operationId` = function name. Keep `formats`, `ready`, `limits`; add `list_converters`, `get_converter` (and add both to `OPERATION_IDS` in `api/tests/test_openapi.py`).
- Every operation documents `400`; path-parameter ones `404` (`error_responses(...)`).
- No change to `catalog_schemas.py` models, no new settings, no new Redis keys.
- Python style: PEP 695, lazy annotations (no `from __future__`), `except A, B:`, imports for annotations only under `TYPE_CHECKING`.
- Commits: Conventional Commits, `Refs #45 #44` in the body; never `--no-verify`; re-stage after hooks fix files.
- LF line endings, UTF-8.

## Review Focus

- Filter values with odd case or spaces (`?group= Image `, `?source=JPEG`) resolve like the CLI (trim, lowercase, aliases): tested in Task 1.
- Several unknown filter values at once give one `400` with one entry per parameter: tested in Task 3.
- `?converter=webp&source=jpg` with no overlap gives `200` and empty `formats`, not an error: tested in Task 1 and 3.
- `free_space()` raising `OSError` (storage gone) makes `/ready` 503 with the disk message, never 500: tested in Task 5.
- `If-None-Match` with a weak tag (`W/"..."`, as nginx gzip sends back) or a list still answers `304`: tested in Task 7.

---

### Task 1: Core `filter_catalog` and `availability`

**Files:**
- Modify: `core/convertly_core/framework/catalog.py`
- Modify: `core/convertly_core/infra/items.py`
- Test: `core/tests/framework/test_catalog.py`, `core/tests/infra/test_items.py`

**Interfaces:**
- Produces (catalog.py):
  - `@dataclass(frozen=True, slots=True) class CatalogFilter: source: str | None = None; target: str | None = None; group: str | None = None; converter: str | None = None`
  - `type FilterField = Literal["source", "target", "group", "converter"]`
  - `@dataclass(frozen=True, slots=True) class FilterProblem: field: FilterField; value: str; suggestions: tuple[str, ...]`
  - `class CatalogFilterError(ValueError)` with `__init__(self, problems: Sequence[FilterProblem])`, attribute `problems: tuple[FilterProblem, ...]`; `str()` lists them.
  - `def filter_catalog(cat: Catalog, f: CatalogFilter) -> Catalog`
- Produces (items.py): `NO_WORKER_REASON: Final = "No running worker can do this conversion."` and `def availability(capable: Capabilities) -> Availability` (moved from `api/convertly_api/system/service.py`'s `by_workers`; `Availability` imported from catalog under `TYPE_CHECKING`).

- [ ] **Step 1: Write failing tests** in `test_catalog.py` (use the real registry's `catalog()`, which has `image` and `webp`):
  - `test_filter_catalog_without_filters_keeps_everything`: `filter_catalog(cat, CatalogFilter()) == cat`.
  - `test_filter_by_source_takes_aliases_and_case`: `CatalogFilter(source=" JPEG ")` → `[r.format for r in out.formats] == ["jpg"]`.
  - `test_filter_by_target_keeps_the_rows_other_targets`: `target="webp"` → every row has a `webp` target, and the `png` row still has its `jpg` target.
  - `test_filter_by_group`: `group="Image"` → every row's category is `image`.
  - `test_filter_by_converter_trims_targets_and_converters`: `converter="webp"` → every target's converter is `webp`, `[c.name for c in out.converters] == ["webp"]`.
  - `test_filters_combine_and_may_leave_nothing`: pick a source with no `webp` target from `cat` (e.g. `webp` itself if it has none; compute it in the test) with `converter="webp"` → `out.formats == []`, `out.categories == cat.categories`.
  - `test_unknown_values_are_all_reported`: `CatalogFilter(source="pgn", group="imgae", converter="imag")` raises `CatalogFilterError`; `[p.field for p in err.problems] == ["source", "group", "converter"]`; suggestions contain `"png"`, `"image"`, `"image"` respectively; `value` is as given.
  - `test_extensions_are_not_formats_in_filters`: `source=".png"` raises (the CLI's `--from` refuses it too).
- [ ] **Step 2: Write failing test** in `test_items.py`: `test_availability_follows_live_workers`: with `{"fast": {"image"}}` → `availability(...)(ImageConverter) is None`, webp class → `NO_WORKER_REASON`; with `{"fast": None}` → both None; with `{}` → both `NO_WORKER_REASON`.
- [ ] **Step 3: Run** `uv run pytest core/tests/framework/test_catalog.py core/tests/infra/test_items.py -n 0` → FAIL (import errors).
- [ ] **Step 4: Implement.** Validation order source, target, group, converter. Format values via `_canonical` after `strip().lower()` refusing values starting with `.` or containing `/` (only names and aliases; `_canonical` may accept a dotted extension, check and refuse explicitly), suggestions `suggest_format(value)`. Group and converter suggestions: `difflib.get_close_matches(typed, names, n=3, cutoff=0.6)`. Filtering as spec §4.1; result `Catalog(categories=cat.categories, formats=rows, converters=[c for c in cat.converters if c.name in used])` where `used` is the converters of the remaining targets.
- [ ] **Step 5: Run** the same tests → PASS. Then `uv run ruff check core && uv run ty check`.
- [ ] **Step 6: Commit** `feat(be): filter the catalog in core`.

### Task 2: CLI `formats` flags use `filter_catalog`

**Files:**
- Modify: `cli/convertly_cli/formats/select.py`
- Test: `cli/tests/formats/test_formats.py` (existing tests must pass unchanged)

**Interfaces:**
- Consumes: `CatalogFilter`, `CatalogFilterError`, `filter_catalog` (Task 1).

- [ ] **Step 1: Write failing test** `test_flags_report_the_first_bad_flag_only`: `formats --from pgn --group imgae` exits with the usage code and stderr has `--from: unknown format 'pgn'` and no `--group`.
  (May pass already; it pins the behaviour across the refactor.)
- [ ] **Step 2: Refactor `from_flags(cat, f)`**: build `CatalogFilter` from `Filters`, call `filter_catalog`; on `CatalogFilterError` take `problems[0]` and return `_usage` with today's exact messages per field (`--from: unknown format '{v}'.`, `--to: unknown format '{v}'.`, `--group: unknown category '{v}'.`, `--converter: unknown converter '{v}'.`) and its suggestions. The options table for `--converter` comes from the unfiltered `cat.converters` (spec §5). Keep the `_empty_line` trail. Delete `_format_flag`, `_group_flag`, `_converter_flag` if unused.
- [ ] **Step 3: Run** `uv run pytest cli/tests/formats -n 0` → PASS.
- [ ] **Step 4: Commit** `refactor(be): use the core catalog filter in formats`.

### Task 3: `/formats` query filters

**Files:**
- Modify: `api/convertly_api/system/router.py`, `api/convertly_api/system/service.py`, `api/convertly_api/common/errors.py`
- Test: `api/tests/test_foundation.py` (or a new `api/tests/system/test_formats.py`; move nothing else)

**Interfaces:**
- Consumes: Task 1 (`filter_catalog`, `CatalogFilterError`, `availability`, `NO_WORKER_REASON`).
- Produces: `class UnknownFilterValueHttpError(InvalidFieldHttpError)` with `__init__(self, problems: Sequence[FilterProblem])` setting `self.errors` to one `error_out(ErrorCode.INVALID_FIELD, message, ErrorTargetOut(type="parameter", name=p.field))` per problem; message per spec: ``Unknown format `pgn` in `source`. Did you mean: png?`` (`category` for group, `converter` for converter; no hint when no suggestions). `service.supported_formats(redis: Redis, f: CatalogFilter) -> FormatsOut`.

- [ ] **Step 1: Write failing tests:**
  - `test_formats_filter_by_source`: `GET /api/v1/formats?source=png` → `[r["format"] for r in body["formats"]] == ["png"]`.
  - `test_formats_filter_by_group_and_converter`: `?group=image&converter=webp` → every target's converter is `"webp"`, `[c["name"] for c in body["converters"]] == ["webp"]`.
  - `test_formats_filter_with_no_match_is_empty`: same no-overlap pair as Task 1 → 200, `formats == []`.
  - `test_formats_unknown_filters_are_400_per_parameter`: `?source=pgn&group=imgae` → 400, codes `["invalid_field", "invalid_field"]`, targets `[{"type": "parameter", "name": "source"}, {"type": "parameter", "name": "group"}]`, first message contains `` `pgn` `` and `png`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** Router takes `source: str | None = None, target: ..., group: ..., converter: ...` as `Query(description=..., examples=[...])` parameters, documents `UnknownFilterValueHttpError` in `responses`, passes `CatalogFilter(...)`. Service uses `availability(await worker_converters(redis))`, then `filter_catalog`, catching `CatalogFilterError` → `UnknownFilterValueHttpError(err.problems)`. Remove `NO_WORKER_REASON` from `system/service.py` (import from items where needed). Add the new error class to whatever lists every error class if a test demands it (`test_every_error_code_has_its_http_error_class` only needs one per code; `INVALID_FIELD` already has one).
- [ ] **Step 4: Run** `uv run pytest api/tests -n 0 -k formats` → PASS.
- [ ] **Step 5: Commit** `feat(be): filter /formats by source, target, group and converter`.

### Task 4: `converters/` domain

**Files:**
- Create: `api/convertly_api/converters/__init__.py`, `router.py`, `service.py`, `schemas.py`
- Modify: `api/convertly_api/router.py` (include after `system`), `api/tests/test_openapi.py` (`OPERATION_IDS`)
- Test: `api/tests/converters/test_converters.py` (+ empty `__init__.py` if sibling test folders have one)

**Interfaces:**
- Consumes: `availability`, `worker_converters` (core items); `registry.classes()`, `registry.describe(name)`; `FORMATS`, `CATEGORIES`.
- Produces:
  - `schemas.py`: `converter_href(name: str) -> str` (from `API_V1`); `ConverterOut(BaseModel)` fields `name, label, categories: list[str], sources: list[str], targets: list[str], queue: Literal["fast", "slow"], available: bool, reason: str | None, href: str`; `ConverterDetailOut(ConverterOut)` + `options_schema: dict[str, JsonValue]`; `ConvertersOut(BaseModel)`: `converters: list[ConverterOut]`.
  - `service.py`: `async def list_converters(redis: Redis) -> ConvertersOut`, `async def get_converter(redis: Redis, name: str) -> ConverterDetailOut` (raises `NotFoundHttpError("Converter")`).
  - `router.py`: `router = APIRouter(tags=["converters"])`; `GET /converters` → `list_converters`, `GET /converters/{name}` → `get_converter`; both document `ServiceUnavailableHttpError`, the detail also `NotFoundHttpError`.

- [ ] **Step 1: Write failing tests:**
  - `test_list_converters_in_registration_order`: names equal `[c.name for c in registry.classes()]`; the `image` entry has `label == "Image"`, `categories == ["image"]`, `"png" in sources`, `"jpg" in targets`, `queue == "fast"`, `href == "/api/v1/converters/image"`.
  - `test_converters_follow_live_workers`: with `add_worker("w1", "fast", ["image"])` → image `available is True, reason is None`, webp `available is False, reason == NO_WORKER_REASON`.
  - `test_get_converter_has_the_raw_options_schema`: `GET /api/v1/converters/image` → `body["options_schema"] == registry.describe("image")` and the summary fields as above.
  - `test_unknown_converter_is_404`: `/api/v1/converters/nope` → `assert_error(..., 404, "not_found")`.
  - `test_converters_with_redis_down_is_503` (`redis_down` fixture) for both routes.
  - `test_converters_need_no_session`: no `set-cookie` in the list response.
- [ ] **Step 2: Run** → FAIL (404 route).
- [ ] **Step 3: Implement.** Categories: sorted unique `FORMATS[s].category` by `list(CATEGORIES).index`. `get_converter` looks up `registry.classes()` by exact name; `registry.describe` for the schema. Redis errors become 503 the way `/formats` gets it today (check how `supported_formats` reaches 503: the global `RedisError` handler; reuse it, add nothing).
- [ ] **Step 4: Run** `uv run pytest api/tests/converters api/tests/test_openapi.py -n 0` → PASS.
- [ ] **Step 5: Commit** `feat(be): list converters with their options schema`.

### Task 5: `/ready` per queue and free disk

**Files:**
- Modify: `api/convertly_api/system/repository.py`, `service.py`, `schemas.py`, `router.py` (docstring)
- Test: `api/tests/test_foundation.py` (update the three `ready` tests)

**Interfaces:**
- Produces: `repository.live_workers_by_queue(redis: Redis) -> dict[str, int]` (replaces `live_workers`); `service.QUEUES: Final = ("fast", "slow")`; `ReadyOut` gains `disk: bool` and `queues: dict[str, int]` (both queues always present).

- [ ] **Step 1: Write failing tests** (set free space with `monkeypatch.setattr(storage, "free_space", lambda: N)`; the conftest's `settings` gets `min_free_space` default 1 GB, so set a big value for ready cases):
  - `test_ready_needs_a_worker_per_queue_and_free_disk`: workers `w1` fast and `w2` slow, free = `settings.min_free_space` → 200, body `{"status": "ready", "redis": True, "storage": True, "disk": True, "workers": 2, "queues": {"fast": 1, "slow": 1}}`.
  - `test_ready_without_a_slow_worker_is_503`: only fast → 503 `service_unavailable`, a message `"No worker is live on the slow queue."`, `Retry-After` > 0.
  - `test_ready_with_low_disk_is_503`: free = `min_free_space - 1` → 503 with `"Storage is almost full."`.
  - `test_ready_when_free_space_fails_is_503`: `free_space` raises `OSError` → 503 with `"Storage is almost full."`.
  - Existing no-worker test: both queue messages present; Redis-down test unchanged.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** Repository: SCAN `keys.WORKER_PATTERN` with `count=SCAN_COUNT` (from items), `HGET queue`, skip None, `RedisError, OSError` → `{}`. Service: disk check in `asyncio.to_thread` (as `_storage_writable`), `OSError` → False; problems in the order of spec §4.4's table; `queues = {q: counts.get(q, 0) for q in QUEUES}`, `workers = sum(counts.values())`.
- [ ] **Step 4: Run** `uv run pytest api/tests -n 0 -k ready` → PASS.
- [ ] **Step 5: Commit** `feat(be): check every queue and free disk in /ready`.

### Task 6: `/limits` additions

**Files:**
- Modify: `api/convertly_api/system/schemas.py`, `service.py`
- Test: `api/tests/test_foundation.py`

**Interfaces:**
- Produces: `RateLimitsOut(BaseModel)`: `session, upload, write, read: int`; `LimitsOut` gains `max_input_size: int`, `max_image_pixels: int`, `conversion_timeout_seconds: float`, `queue_timeout_seconds: float`, `rate_limits: RateLimitsOut | None` (descriptions per spec §4.5, incl. "one IP gets twice that; `session` counts per IP only").

- [ ] **Step 1: Write failing tests:** extend `test_limits_report_quotas` with `max_input_size == int(settings.core.max_input_size)`, `max_image_pixels == settings.core.max_image_pixels`, the two timeouts, and `rate_limits is None` (conftest disables rate limits; check, else assert the dict). Add `test_limits_report_rate_limits_when_on`: `use_settings(settings.model_copy(update={"rate_limits_enabled": True}))` (or build `Settings(...)` as the conftest does) → `rate_limits == {"session": settings.rate_limit_session_per_minute, "upload": ..., "write": ..., "read": ...}`. If enabling limits needs Redis in that client, the fake Redis is there.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `-k limits` → PASS.
- [ ] **Step 5: Commit** `feat(be): report timeouts, input and rate limits in /limits`.

### Task 7: `ETag` revalidation on discovery reads

**Files:**
- Modify: `api/convertly_api/common/http.py`, `api/convertly_api/common/openapi.py`, `system/router.py`, `converters/router.py`
- Test: `api/tests/common/test_http.py` (new), `api/tests/test_foundation.py`

**Interfaces:**
- Produces: `revalidated(request: Request, model: BaseModel) -> Response` in `common/http.py`; in `common/openapi.py` `NOT_MODIFIED: dict[int | str, dict[str, Any]]` (the `304` entry with `ETag` and `Cache-Control` headers) and `type IfNoneMatchHeader = Annotated[str | None, Header(...)]` only if needed for docs (the helper reads `request.headers` itself, so a documented header parameter is optional; add it via `openapi_extra` or the alias, whichever matches `files/openapi.py`).
- `formats`, `limits`, `list_converters`, `get_converter` declare `response_model=<Out>`, `responses={**error_responses(...), **NOT_MODIFIED}`, return type `Response`, and `return revalidated(request, await service....)`.

- [ ] **Step 1: Write failing tests:**
  - `test_revalidated_sets_etag_and_no_cache` (unit, build a `Request` from a scope or go through the client): 200, `ETag` is `"` + 32 hex + `"`, `Cache-Control == "no-cache"`, body equals `model.model_dump(mode="json")`.
  - `test_discovery_reads_answer_304_on_a_matching_etag`: for each of `/api/v1/formats`, `/api/v1/limits`, `/api/v1/converters`, `/api/v1/converters/image`: second GET with `If-None-Match: <etag>` → 304, empty body, same `ETag`; with `W/<etag>` → 304; with `"other", <etag>` → 304; with `"other"` → 200.
  - `test_formats_etag_changes_when_a_worker_starts`: ETag before and after `add_worker("w1", "fast", ["image"])` differ.
  - `test_ready_has_no_etag`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `uv run pytest api/tests -n 0` → PASS (incl. `test_openapi.py`: 400 documented etc.).
- [ ] **Step 5: Commit** `feat(be): revalidate discovery reads with etag`.

### Task 8: Contract, docs, full check

**Files:**
- Modify: `docs/openapi.json`, `src/frontend/src/lib/api/schema.d.ts` (generated), `src/backend/AGENTS.md`, this plan's and the spec's Status (`Done`)

- [ ] **Step 1:** From the repo root, `make api-types`; check `git diff --stat` shows both generated files.
- [ ] **Step 2:** `src/backend/AGENTS.md`: add `converters/` to the domain list ("`system/`, `sessions/`, `files/`, `conversions/`, `batches/`, `shares/`" and the note that a domain without its own keys has no repository), `revalidated` in the `http.py` entry of `common/`, `filter_catalog` next to the catalog lookups in the CLI section ("Shared lookups ... come from `convertly_core.framework.catalog`"), and `availability` in the `infra/items.py` list.
- [ ] **Step 3:** `make check` from the repo root → all green (lint, typecheck, tests both sides, docs-check).
- [ ] **Step 4: Commit** `docs: document the discovery routes` (stage the generated files too).
