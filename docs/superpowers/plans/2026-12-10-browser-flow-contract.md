# Browser-flow contract Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-10 | 2026-12-10 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
> Every subagent that writes code loads `superpowers:test-driven-development` first and follows it.

**Goal:** Finish the API contract the frontend's upload → convert → download flow builds on (stream B of epic #44).

**Architecture:** Changes stay inside the existing domain layout of `convertly_api` (`files/`, `conversions/`,
`common/`), plus the shared Lua scripts and their argument builders in `convertly_core.infra` for the finish-based
TTL, and one line in the frontend's `client.ts`. No new keys, no new services.

**Tech Stack:** Python 3.14, FastAPI, Starlette 1.10, Redis Lua scripts (fakeredis in tests), pytest; React +
`openapi-fetch` + vitest on the frontend.

**Spec:** [`docs/superpowers/specs/2026-12-10-browser-flow-contract-design.md`](../specs/2026-12-10-browser-flow-contract-design.md).
Read it before any task; section numbers below (§1–§10) refer to it.

## Global Constraints

- Branch `yehor/browser-flow-contract` from `master`. Commits follow `.gitmessage` (`feat(be): ...`, `feat(shared): ...`
  when the OpenAPI schema or frontend changes), LF line endings, never `--no-verify`.
- Backend conventions in `src/backend/AGENTS.md` apply in full: router/service/repository layers, every error a
  `...HttpError` subclass of `ApiError` with its own `ErrorCode`, `HTTPStatus` members, no settings dependency,
  Lua only in `.lua` files, keys from `convertly_core.infra.keys`.
- Adding an `ErrorCode` is a contract change: new codes are exactly `digest_mismatch`, `csrf_header_missing`,
  `storage_unavailable`.
- Run backend commands from `src/backend` with `uv run` (`uv run pytest`, `uv run ruff check --fix .`,
  `uv run ruff format .`, `uv run ty check`).
- Any task that changes routes, models or errors ends with `make api-types` from the repo root and commits
  `docs/openapi.json` and `src/frontend/src/lib/api/schema.d.ts` with it.
- A changed key lifetime or script behaviour updates `docs/info/redis-keys.md` (and its `Updated` date) in the same
  task.
- `make check` passes at the end of every task.

## Review Focus

1. **Existing tests after the CSRF middleware.** Every `TestClient(app)` that POSTs or DELETEs with a cookie gets
   `403` once Task 3 lands; all of them must go through the `browser_client()` helper (Task 3 pins it).
2. **`FileNotFoundError` is an `OSError`.** The storage → `503` mapping must keep a vanished blob at `404`
   (Task 4 test `test_missing_blob_is_still_404`).
3. **Content-Digest on a body refused for size.** A `413` must win over `digest_mismatch` and leave nothing staged
   (Task 1 test `test_oversized_upload_with_digest_is_413_and_leaves_nothing`).
4. **Pagination across equal `created_at`.** Two conversions in the same millisecond must both appear, once each,
   across a page boundary (Task 7 test `test_pages_split_inside_one_millisecond`).
5. **One-shot with the text parts after the file.** The most common browser `FormData` order puts `file` first;
   the submit must still see `targets` and `options` (Task 8 test `test_one_shot_fields_after_the_file`).

---

## Part 1: files, CSRF, OpenAPI (spec §1–§6)

### Task 1: `Content-Digest` on upload (§2)

**Files:**
- Create: `src/backend/api/convertly_api/files/digest.py`
- Modify: `src/backend/api/convertly_api/common/errors.py` (codes and classes),
  `src/backend/api/convertly_api/files/uploads.py` (`receive_upload`), `src/backend/api/convertly_api/files/router.py`
- Test: `src/backend/api/tests/files/test_digest.py` (create `tests/files/`; move nothing else), `src/backend/api/tests/test_files.py`

**Interfaces:**
- Produces: `parse_content_digest(value: str | None) -> bytes | None` (the 32-byte SHA-256, or None when absent or
  without a `sha-256` member); `receive_upload(request, storage, limit, *, expected_sha256: bytes | None = None) -> Upload`;
  `DigestMismatchHttpError` (400, `digest_mismatch`), `InvalidDigestHttpError(InvalidFieldHttpError)` with default
  target `header` / `Content-Digest`.

- [ ] **Step 1: Write the failing parser tests** in `tests/files/test_digest.py`:
  `parse_content_digest(None) is None`; `"sha-256=:<b64 of 32 bytes>:"` returns those bytes;
  `"sha-512=:<b64>:, sha-256=:<b64>:"` returns the sha-256 bytes; `"sha-512=:<b64>:"` is None;
  a parameter (`sha-256=:<b64>:;foo=1`) is ignored; `"sha-256=abc"`, `"sha-256=:!!!:"` and a 31-byte value raise
  `InvalidDigestHttpError`.
- [ ] **Step 2: Run** `uv run pytest api/tests/files/test_digest.py -n 0` — FAIL (module missing).
- [ ] **Step 3: Implement `parse_content_digest`** in `files/digest.py`: split members on `,`, strip, drop `;`
  parameters, split each on the first `=`, keys lower-cased; a `sha-256` value must be `:` + strict base64 + `:`
  decoding to 32 bytes. No new dependency. Add `ErrorCode.DIGEST_MISMATCH`, `DigestMismatchHttpError`
  (message "The file does not match its `Content-Digest`.") and `InvalidDigestHttpError` to `common/errors.py`.
- [ ] **Step 4: Run** the parser tests — PASS.
- [ ] **Step 5: Write failing upload tests** in `test_files.py`:
  `test_upload_with_matching_digest_is_201`; `test_upload_with_wrong_digest_is_400_and_stores_nothing` (code
  `digest_mismatch`; no `file:*` key, no blob, no file in storage's `tmp/`);
  `test_upload_with_malformed_digest_is_400` (code `invalid_field`, target name `Content-Digest`);
  `test_upload_with_only_other_algorithms_is_201`;
  `test_oversized_upload_with_digest_is_413_and_leaves_nothing` (use the `tiny_limit` fixture).
- [ ] **Step 6: Run** — FAIL.
- [ ] **Step 7: Wire it**: the router parses the header before reading the body and passes `expected_sha256` to
  `receive_upload`, which compares `digest.digest()` after streaming and, on a mismatch, unlinks the staged file and
  raises `DigestMismatchHttpError` (before rename, `detect_format` and `save_file`). Document the header on
  `upload_file` (`Header(alias="Content-Digest", description=...)` saying it covers the file's bytes, not the
  multipart body) and add both new errors to its `error_responses`.
- [ ] **Step 8: Run** `uv run pytest api/tests/test_files.py api/tests/files -n 0` — PASS; then `make api-types`.
- [ ] **Step 9: Commit** `feat(shared): check content-digest on upload`.

### Task 2: `GET /v1/files?sha256=` (§1)

**Files:**
- Modify: `files/repository.py`, `files/service.py`, `files/schemas.py`, `files/router.py`
- Test: `src/backend/api/tests/test_files.py`

**Interfaces:**
- Produces: `repository.find_upload(redis, *, owner: str, sha256: str, now: int) -> FileRecord | None`;
  `service.find_files(redis, session: Session | None, sha256: str) -> list[FileRecord]`;
  `FileListOut(items: list[FileOut])`; route function `find_files` (`GET /files`).

- [ ] **Step 1: Write failing tests**: `test_find_by_hash_returns_this_sessions_upload` (sha256 from the upload
  response, upper-cased in the query still matches); `test_find_by_hash_ignores_another_sessions_file` (other
  session uploads the same bytes; this one gets `items == []`); `test_find_by_hash_without_a_session_is_empty_and_sets_no_cookie`;
  `test_find_by_hash_never_finds_a_result_file`; `test_find_by_hash_needs_a_valid_hash` (parametrized `"abc"`,
  64 × `"g"`: `400 invalid_field`, target `{type: parameter, name: sha256}`; missing parameter: `400 missing_field`);
  `test_find_by_hash_skips_an_expired_file`.
- [ ] **Step 2: Run** — FAIL (405 / 404).
- [ ] **Step 3: Implement**: `find_upload` does `GET files:hash:{owner}:{sha256}` (`keys.files_hash`) then
  `get_file`; `find_files` lower-cases and returns `[]` without a session; the route takes
  `sha256: Annotated[str, Query(pattern="^[0-9A-Fa-f]{64}$", description=...)]` with `OptionalSessionDep` and
  `responses=error_responses(SessionExpiredHttpError)`.
- [ ] **Step 4: Run** — PASS; `make api-types`.
- [ ] **Step 5: Commit** `feat(shared): find this session's files by hash`.

### Task 3: CSRF header (§3)

**Files:**
- Create: `src/backend/api/convertly_api/common/csrf.py`
- Modify: `common/errors.py`, `main.py`, `src/backend/api/tests/conftest.py`, every test file that builds
  `TestClient(app)` (`test_files.py`, `test_conversions.py`, `test_sessions.py`,
  `src/backend/integration_tests/test_end_to_end.py`), `src/frontend/src/lib/api/client.ts`,
  `src/backend/AGENTS.md` (Sessions bullet: the header rule)
- Test: `src/backend/api/tests/test_csrf.py`, `src/frontend/src/lib/api/client.test.ts`

**Interfaces:**
- Produces: `CsrfMiddleware(app: ASGIApp)` (pure ASGI), `CSRF_HEADER: Final = "X-Requested-With"`,
  `CsrfHeaderMissingHttpError` (403, `csrf_header_missing`, message "State-changing requests need the
  `X-Requested-With` header."); test helper `browser_client() -> TestClient` in `api/tests/conftest.py` returning
  `TestClient(app, headers={"X-Requested-With": "test"})`, which the `client` fixture also uses.

- [ ] **Step 1: Write failing tests** in `test_csrf.py`, using a plain `TestClient(app)` (no default header):
  `test_cookie_post_without_header_is_403` (get a cookie with `GET /api/v1/session`, then `POST /api/v1/files`:
  403, code `csrf_header_missing`, `X-Request-ID` echoed and equal to `trace`);
  `test_refusal_reads_no_body` (send a body whose iterator raises if consumed: still 403);
  `test_cookie_delete_without_header_is_403`; `test_cookie_post_with_header_passes`;
  `test_bearer_post_without_header_passes` (token from `POST /api/v1/sessions`, no cookie jar);
  `test_cookie_with_basic_authorization_is_still_403`; `test_post_without_cookie_passes_the_check`
  (`POST /api/v1/sessions`: 201); `test_get_with_cookie_needs_no_header`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement `CsrfMiddleware`** per §3: refuse when method ∉ {GET, HEAD, OPTIONS}, path starts with
  `/api/`, the `Cookie` header holds `COOKIE_NAME` (`starlette.requests.cookie_parser`), `Authorization` does not
  start with `bearer ` (case-insensitive), and `X-Requested-With` is empty or absent. Answer with
  `error_response(...)` from the error class, without calling the app. Register it in `create_app` **before**
  `RequestIdMiddleware` is added (so request ids run outside it).
- [ ] **Step 4: Run** `test_csrf.py` — PASS. Run the whole API suite — expect failures from tests using
  `TestClient(app)`.
- [ ] **Step 5: Switch every `TestClient(app)` in the files listed above to `browser_client()`** (keep the one in
  `test_csrf.py` plain), make the `client` fixture use it, then run `uv run pytest` — PASS.
- [ ] **Step 6: Frontend**: write `client.test.ts` asserting a call through `api` sends `X-Requested-With:
  convertly` (stub `globalThis.fetch`, read the `Request` headers); run `bun run test` — FAIL; add
  `headers: { 'X-Requested-With': 'convertly' }` to `createClient`; run — PASS.
- [ ] **Step 7: Commit** `feat(shared): require x-requested-with on cookie writes`.

### Task 4: storage errors → `503` (§6)

**Files:**
- Modify: `common/errors.py`, `files/service.py`, `files/uploads.py`, `files/router.py`
- Test: `src/backend/api/tests/test_files.py`

**Interfaces:**
- Produces: `ErrorCode.STORAGE_UNAVAILABLE`, `StorageUnavailableHttpError(ServiceUnavailableHttpError)` (same
  `Retry-After` as its parent, message "File storage is temporarily unavailable. Retry later.");
  `files.service.in_storage[T](call: Callable[..., T], *args: object) -> Awaitable[T]` (runs `call` in a thread;
  `FileNotFoundError` passes through, any other `OSError` is logged with `logger.error` and raised as
  `StorageUnavailableHttpError` from None). Task 8 reuses it.

- [ ] **Step 1: Write failing tests** (monkeypatch `LocalStorage` methods to raise `OSError(28, "No space")`):
  `test_upload_when_staging_fails_is_503` (patch `anyio.open_file` as used by `files.uploads`),
  `test_upload_when_saving_fails_is_503_and_leaves_nothing_staged` (`save_file`),
  `test_download_when_storage_fails_is_503` (`exists`); each asserts `503`, code `storage_unavailable`,
  `Retry-After: 5`, and no OS text in the body; `test_missing_blob_is_still_404` (delete the blob file, download → 404).
- [ ] **Step 2: Run** — FAIL (500).
- [ ] **Step 3: Implement**: route `store_upload`'s and `download`'s storage calls through `in_storage`; in
  `receive_upload`, turn an `OSError` (not `FileNotFoundError`) from staging or the rename into
  `StorageUnavailableHttpError` after the existing unlink. Add the error to the upload and download
  `error_responses`.
- [ ] **Step 4: Run** — PASS; `make api-types`.
- [ ] **Step 5: Commit** `feat(be): answer storage failures with 503`.

### Task 5: `ETag`, `304` and download headers (§5)

**Files:**
- Modify: `files/service.py` (`Download` gains `etag: str`), `files/router.py` (`download_file`)
- Test: `src/backend/api/tests/test_files.py`

**Interfaces:**
- Produces: `etag_matches(if_none_match: str | None, etag: str) -> bool` in `files/service.py` (weak comparison,
  comma lists, `*`); `Download.etag == f'"{record.sha256}"'`.

- [ ] **Step 1: Write failing tests**: `test_download_etag_is_the_hash` (`ETag == '"<sha256>"'`,
  `Cache-Control == "private, no-cache"`); `test_matching_if_none_match_is_304` (parametrized: exact, `W/"<sha>"`,
  `"x", "<sha>"`, `*`; status 304, empty body, `ETag` present); `test_other_if_none_match_is_200`;
  `test_if_none_match_on_another_sessions_file_is_404`; `test_range_still_gives_206`
  (`Range: bytes=0-9` → 206, 10 bytes, `Content-Range`); `test_if_range_with_the_etag_gives_206` and
  `test_if_range_with_another_tag_gives_200`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement**: the route takes `if_none_match: Annotated[str | None, Header(alias="If-None-Match")]`,
  checks ownership and `download` first, returns `Response(status_code=HTTPStatus.NOT_MODIFIED, headers=...)` on a
  match, else the `FileResponse` with `headers={"ETag": ..., "Cache-Control": "private, no-cache",
  "X-Content-Type-Options": "nosniff"}` (Starlette `setdefault`s its own tag, so ours wins).
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(be): serve downloads with a content etag and 304`.

### Task 6: OpenAPI polish (§4)

**Files:**
- Modify: `main.py` (`generate_unique_id_function`), `common/openapi.py`, `common/errors.py` (`error_responses`
  examples), `router.py` (router-level `400`), every domain's `schemas.py` and `system/schemas.py` (examples),
  `files/router.py` (download headers and statuses)
- Test: `src/backend/api/tests/test_openapi.py`

**Interfaces:**
- Consumes: `CsrfHeaderMissingHttpError` (Task 3).
- Produces: `operationId`s exactly as listed in §4 (plus `find_files` from Task 2); `openapi.install` adds `403`
  (`CsrfHeaderMissingHttpError`'s body) to every `post`/`put`/`patch`/`delete` operation centrally.

- [ ] **Step 1: Write failing tests** in `test_openapi.py` over `app.openapi()`:
  `test_operation_ids_are_the_function_names` (the set of ids equals the 17 names in §4 plus `find_files`);
  `test_every_operation_documents_400`; `test_path_parameter_operations_document_404`;
  `test_mutating_operations_document_403`; `test_every_error_response_has_an_example_with_its_code` (each
  `application/json` error content has `examples`, each example's `errors[0].code` appears in the description);
  `test_models_have_examples` (every `components.schemas` entry whose name ends in `In` or `Out` and has no `enum`
  carries `examples`); `test_download_documents_range_and_caching` (parameters `Range`, `If-None-Match`; responses
  `200`, `206`, `304`, `416`; `200`/`206` headers `ETag`, `Accept-Ranges`, `Content-Disposition`; `206` header
  `Content-Range`).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement**: `FastAPI(..., generate_unique_id_function=lambda route: route.name)`; add
  `BadRequestHttpError` to `api_router`'s `responses`; `error_responses` emits `examples` keyed by error code, each a
  dumped `ErrorResponseOut` with `trace` `"8f14e45f-ceea-467f-a8c5-5c5e7b5a1e9d"`; `openapi.install` adds the 403;
  `json_schema_extra={"examples": [...]}` on each `In`/`Out` model; the download's `responses` and `openapi_extra`
  declare the headers and statuses. For `416`, send a bad `Range` in a quick test first: if Starlette answers with
  its plain-text body, document it as `text/plain`; if it goes through our `HTTPException` handler, use
  `error_responses`.
- [ ] **Step 4: Run** `uv run pytest` — PASS; `make api-types`; run `bun run typecheck` (or `make typecheck-fe`) to
  confirm the frontend still compiles with the renamed `operations`.
- [ ] **Step 5: Commit** `feat(shared): name operations and document examples and errors`.

## Part 2: conversions (spec §7–§10)

### Task 7: result TTL from finish, the owner index, pagination and `trace` (§7, §8, §9)

These three share `conversions/repository.py`, `schemas.py` and the owner index, so they land together.

**Files:**
- Modify: `src/backend/core/convertly_core/infra/scripts.py` (`succeed_args`, `finish_args`, `cancel_args`,
  new `finished_expiry`), `core/convertly_core/infra/lua/succeed.lua`, `finish.lua`, `cancel.lua`,
  `api/convertly_api/conversions/lua/create_conversion.lua` and its caller in `conversions/repository.py`,
  `worker/convertly_worker/tasks.py` (result record expiry), `conversions/repository.py`, `service.py`,
  `schemas.py`, `router.py`, `common/errors.py`, `docs/info/redis-keys.md`
- Test: `core/tests/infra/test_scripts.py`, `worker/tests/test_tasks.py`, `api/tests/test_conversions.py`,
  `api/tests/conversions/test_pages.py` (create the folder)

**Interfaces:**
- Produces: `finished_expiry(now: int) -> int` (`now + settings.file_ttl_seconds * 1000`) in
  `convertly_core.infra.scripts`; the three arg builders pass `str(finished_expiry(now))` instead of
  `conv.expires_at` and add `keys.convs_owner(conv.owner)` as their **last** KEY;
  `repository.list_page(redis, *, owner: str, after: PageCursor | None, limit: int, statuses: frozenset[ConversionStatus], targets: frozenset[str]) -> tuple[list[ConversionRecord], PageCursor | None]`;
  `PageCursor` (`@dataclass(frozen=True, slots=True)`: `created_at: int`, `id: str`) with
  `encode() -> str` / `decode(token: str) -> PageCursor` (URL-safe base64 of `"<created_at>:<id>"`, no padding;
  `InvalidPageTokenHttpError(InvalidFieldHttpError)`, target `parameter` / `start`, on any failure);
  `ConversionListOut(items, limit: int, first: str, next: str | None)`; `ConversionOut.trace: str | None`.

- [ ] **Step 1: Failing script tests** in `test_scripts.py`: `test_succeed_expires_from_finish`,
  `test_finish_expires_from_finish`, `test_cancel_of_a_queued_conversion_expires_from_finish` (each: a conv with
  `expires_at = created_at + TTL`, finished at `now = created_at + 10 × TTL`; assert
  `HGET expires_at == now + TTL`, `PEXPIRETIME conv == now + TTL`, the owner index's `PEXPIRETIME >= now + TTL`);
  `test_finish_sets_expires_at_before_emitting` (the event stream's `PEXPIRETIME` follows the new value).
- [ ] **Step 2: Run** `uv run pytest core/tests/infra/test_scripts.py -n 0` — FAIL.
- [ ] **Step 3: Implement** the builders and Lua: in each script, in the branch that ends the conversion,
  `HSET conv expires_at <new>` before `emit`, `PEXPIREAT conv <new>`, `PEXPIREAT <index> <new> GT`. Update the
  `-- KEYS` / `-- ARGV` header comments.
- [ ] **Step 4: Worker**: failing test in `worker/tests/test_tasks.py`
  `test_result_file_expires_with_the_finished_conversion` (result `file:{id}` `expires_at` equals the conversion's
  new `expires_at`); set the result `FileRecord.expires_at = finished_expiry(now)` with the same `now` passed to
  `succeed_args`. Run worker and scheduler suites — PASS (fix tests that asserted the submit-time expiry).
- [ ] **Step 5: Owner index**: in `create_conversion.lua` remove the `ZREMRANGEBYSCORE` and its cutoff ARGV
  (renumber, update the header comment and the repository call). Rename and rewrite
  `test_submit_sets_the_owner_index_expiry_and_drops_old_entries` to `..._and_keeps_old_entries`.
- [ ] **Step 6: Failing pagination tests** in `tests/conversions/test_pages.py` (seed conversions straight into
  fakeredis with `ConversionRecord.to_hash()` and `ZADD convs:owner:{owner}` for control over `created_at`):
  `test_default_page_is_20_newest_first` (25 seeded: 20 items, `limit == 20`, `next` set, `first` without `start`);
  `test_pages_concatenate_without_gaps_or_duplicates` (limit 7 over 25, inserting 3 newer ones between pages:
  the walk returns exactly the original 25 in order); `test_pages_split_inside_one_millisecond`;
  `test_filters_by_status_and_target` (repeated `status`, repeated `target`; `next` keeps the filters);
  `test_limit_bounds` (0 and 101 → `400 invalid_field`); `test_unknown_status_or_target_is_400`;
  `test_bad_start_token_is_400` (target `start`); `test_gone_hashes_are_skipped_and_dropped_from_the_index`;
  `test_late_finished_conversion_is_still_listed` (created `2 × TTL` ago, finished now through `FINISH`);
  `test_no_session_gives_an_empty_page` (`next` null, no cookie set).
- [ ] **Step 7: Run** — FAIL.
- [ ] **Step 8: Implement `list_page`**: walk `ZREVRANGEBYSCORE convs:owner:{owner} <max> -inf LIMIT <offset> 100`
  where `<max>` is `after.created_at` (or `+inf`), skipping members with
  `(score, id) >= (after.created_at, after.id)`; fetch hashes in one pipeline per chunk; `ZREM` ids whose hash is
  gone; keep matches until `limit + 1` are found or the index ends; return `limit` items and the cursor of the last
  one when a `limit + 1`-th exists. Route: `limit: Annotated[int, Query(ge=1, le=100)] = 20`,
  `status: Annotated[list[ConversionStatus] | None, Query()]`, `target: Annotated[list[str] | None, Query()]`
  (keys not in `convertly_core.formats.FORMATS` → `InvalidFieldHttpError`, target `parameter` / `target`), `start: str | None`. `first` and
  `next` are built by `conversions_page_href(*, limit, statuses, targets, start=None) -> str` in `schemas.py`
  (`urlencode` with `doseq=True`). Remove `LIST_LIMIT` and `list_conversions`.
- [ ] **Step 9: `trace`**: failing test `test_conversion_trace_is_the_submit_request_id` (submit with
  `X-Request-ID: abc-123`, `GET` shows `trace == "abc-123"`); add the field from `record.request_id`.
- [ ] **Step 10: Run** `uv run pytest` — PASS. Update `docs/info/redis-keys.md` (`conv:{id}` and result file expire
  `FILE_TTL` after finishing; `convs:owner:{owner}` is extended by finishing scripts and pruned lazily by the list
  walk) and its `Updated` date. `make api-types`.
- [ ] **Step 11: Commit** `feat(shared)!: paginate conversions and expire results from finish`
  (body: `BREAKING CHANGE:` the list response shape gained `limit`/`first`/`next` and returns 20 by default).

### Task 8: one-shot multipart submit (§10)

**Files:**
- Modify: `files/uploads.py` (`MultipartFileReader`, `receive_upload`, `Upload`), `conversions/service.py`,
  `conversions/router.py`, `common/openapi.py` (register `ConversionIn` in components if the manual body drops it)
- Test: `src/backend/api/tests/conversions/test_one_shot.py`, `src/backend/api/tests/test_uploads.py`

**Interfaces:**
- Consumes: `receive_upload(..., expected_sha256=...)` (Task 1), `in_storage` (Task 4), `store_upload`,
  `submit`.
- Produces: `MultipartFileReader(content_type, *, fields: frozenset[str] = frozenset(), before_file: Callable[[Mapping[str, list[str]]], None] | None = None)`
  with `.fields: dict[str, list[str]]`; `TEXT_PART_LIMIT: Final = 64 * 1024`; `Upload.fields: Mapping[str, list[str]]`
  (empty for `POST /files`); `conversion_fields(fields: Mapping[str, list[str]]) -> tuple[list[str], dict[str, JsonValue]]`
  in `conversions/service.py` (targets: each `targets` part is either one format key or a JSON array; options: one
  JSON object; raises `MissingFieldHttpError` / `BatchNotSupportedHttpError` / `InvalidOptionsHttpError`);
  `submit(..., body_hash: str | None = None)`; `submit_upload(redis, storage, upload: Upload, *, owner: str, idempotency_key: str | None) -> ConversionRecord`.

- [ ] **Step 1: Failing reader tests** in `test_uploads.py`: `test_reader_collects_named_text_parts_in_any_order`;
  `test_reader_ignores_unnamed_text_parts`; `test_text_part_over_64_kib_is_malformed`;
  `test_before_file_sees_the_fields_sent_before_the_file` (called once, with only the earlier fields).
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement** in `MultipartFileReader`; `receive_upload` gains
  `fields` and `before_file` and returns them on `Upload`. **Step 4: Run** — PASS.
- [ ] **Step 5: Failing route tests** in `test_one_shot.py` (`browser_client()`, `files={"file": ...}`,
  `data={"targets": "jpg", ...}`): `test_one_shot_queues_the_conversion` (202, `Location`, `Retry-After`, source
  is a new file of the session); `test_one_shot_fields_after_the_file` (build the multipart body by hand with `file`
  first); `test_one_shot_reuses_an_uploaded_file` (same bytes uploaded before: `source.file_id` is that file);
  `test_one_shot_with_two_targets_is_400_before_storing` (fields first: nothing stored;
  `batch_not_supported`); `test_one_shot_bad_options_json_is_400`;
  `test_one_shot_unsupported_target_keeps_the_file` (400; `GET /files?sha256=` finds the file);
  `test_one_shot_idempotent_retry_returns_the_same_conversion`; `test_one_shot_checks_content_digest`;
  `test_json_submit_still_works_and_validates` (missing `file_id` → `400 missing_field`, malformed JSON →
  `400 invalid_request`); `test_other_content_type_is_400` (`text/plain` → `400 invalid_request`).
- [ ] **Step 6: Run** — FAIL.
- [ ] **Step 7: Implement**: `create_conversion` takes `request: Request` instead of `body: ConversionIn` and
  dispatches on the media type: `application/json` → `ConversionIn.model_validate_json(await request.body())`,
  turning a `ValidationError` into `RequestValidationError(errors, body=...)` with `loc` prefixed by `"body"` so the
  existing handler answers it; `multipart/form-data` → `check_declared_size`, `receive_upload` with
  `fields={"targets", "options"}` and `before_file` running `conversion_fields` when they already arrived, then
  `submit_upload`. `submit_upload` stores via `store_upload`, builds `ConversionIn`, and calls `submit` with
  `body_hash` = SHA-256 of the canonical JSON of `{"sha256", "targets", "options"}`. Declare both request bodies in
  `openapi_extra` (`$ref` to `ConversionIn`; the multipart schema with `file` binary, `targets`, `options`), the
  `Content-Digest` header, and the upload errors in `error_responses`.
- [ ] **Step 8: Run** `uv run pytest` — PASS; `make api-types`; re-run `test_openapi.py` (Task 6) — PASS.
- [ ] **Step 9: Commit** `feat(shared): accept the file itself in post /conversions`.

### Task 9: wrap-up

- [ ] **Step 1:** `make check` from the repo root — PASS.
- [ ] **Step 2:** Update the overview's stream B line in `docs/superpowers/specs/2026-12-09-api-epic-remaining-overview.md`
  to say it is built. Commit `docs: mark the browser-flow contract built`.
- [ ] **Step 3:** Open the PR with the template; `Refs #45 #46 #47 #48 #52`.
