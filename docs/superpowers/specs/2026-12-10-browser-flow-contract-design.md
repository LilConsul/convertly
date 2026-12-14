# Browser-flow contract: design

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-10 | 2026-12-10 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

Stream B of the [API epic overview](2026-12-09-api-epic-remaining-overview.md). Tracks parts of
[#45](https://github.com/LilConsul/convertly/issues/45), [#46](https://github.com/LilConsul/convertly/issues/46),
[#47](https://github.com/LilConsul/convertly/issues/47), [#48](https://github.com/LilConsul/convertly/issues/48) and
[#52](https://github.com/LilConsul/convertly/issues/52). The issue bodies are the requirements; this document
records what is in scope, the decisions taken on top of them, and what is left to the builder.

## Why

The frontend's upload, convert and download issues ([#61](https://github.com/LilConsul/convertly/issues/61)–[#63](https://github.com/LilConsul/convertly/issues/63))
build against the generated API types. Live progress (stream A) is merged; what is left is the rest of the contract
the browser flow depends on: skip uploads the session already made, a CSRF guard the frontend must send, stable
OpenAPI names and documented download semantics, and the conversion endpoints in their final shape. Doing it now,
before the frontend writes code against the contract, avoids renaming and reshaping things under it later.

Scope is the whole of stream B, including the two items the frontend could live without (list pagination and the
one-shot submit).

## Goals

- The frontend can list the session's files, get one by id, and ask whether it already has some content (by hash) to skip the upload.
- A client can send `Content-Digest`, and a corrupted upload is refused instead of stored.
- No state-changing request authenticated by the session cookie works without a custom header (CSRF).
- `docs/openapi.json` has short, stable `operationId`s, examples, every error status each route can return, and the
  download's Range, `206`, `ETag` and `304` behaviour.
- A download the browser already has answers `304`.
- A storage failure answers `503` with `Retry-After`, never a bare `500`.
- A result lives `FILE_TTL_SECONDS` after its conversion **finished**, not after it was submitted.
- A conversion carries the `trace` (request id) of the request that submitted it, which the worker already logs.
- `GET /v1/conversions` is paginated and filterable as #47 specifies.
- `POST /v1/conversions` also accepts the file itself (multipart), for drag-and-drop in one request.

## Non-goals

- Several targets in one request (a batch): #51. A one-shot submit with several targets answers
  `400 batch_not_supported`, as the JSON submit does today.
- Rate limits, quotas, free-space checks before an upload, share links: stream C.
- `keep_days`, `delete_after_download`, tus, S3: later in #46 or deferred.
- `more_info` error pages and their location: stream E.
- Frontend screens. The only frontend change is the CSRF header in `client.ts` and the regenerated types.
- Expiring conversions that stay queued or running too long: no code does it today; stream C or #48.
- Errors after the response started (a storage error mid-download): the connection is dropped, as today.
- Migrating old data: nothing is deployed. Old `conv:{id}` hashes keep the expiry they were written with.

## Anti-goals

- `GET /files?sha256=` must never reveal another session's files, not even by status code or timing of an
  obviously different code path.
- The blob address always comes from the hash the server computed, never from `Content-Digest`.
- The CSRF guard must not break the CLI or scripts (bearer tokens) or the SSE `GET`s.
- An upload refused for CSRF, size or digest leaves nothing stored.

## Approaches

Three choices had real alternatives.

**CSRF check: middleware (chosen) or a dependency.** A dependency on the session would only cover routes that
declare it and would run after FastAPI starts handling the body. A pure ASGI middleware covers every current and
future route under `/api/` and refuses before a single byte of an upload is read. Chosen: middleware.

**One-shot submit: the same `POST /conversions` with a second content type (chosen), or a separate route such as
`POST /conversions/upload`.** A separate route is simpler to declare in FastAPI but splits one resource's
creation over two paths and two `operationId`s, and #47 describes it as a form of `POST /conversions`. Chosen: one
route, dispatching on `Content-Type`; the OpenAPI request body lists both `application/json` and
`multipart/form-data`.

**`operationId`: the function name (chosen), `tag_function`, or hand-written ids.** Function names are already
unique, short and read well (`upload_file`, `list_conversions`); a generator keeps them in step with the code.
Hand-written ids drift. Chosen: `generate_unique_id_function` returning `route.name`.

## Design

### 1. `GET /v1/files`: the session's files, by id, by hash or all (#46)

Revised on 2026-12-10 at the user's request. The route was first a hash lookup with a required `sha256`, next to
`GET /v1/files/{file_id}`. Both are now one route: `GET /v1/files` with optional filters, always in the list format.
`GET /v1/files/{file_id}` is gone; `{file_id}/content` and `DELETE /v1/files/{file_id}` stay.

- Only ever this session's unexpired files, uploads and results; another session's are never listed or found.
- Without filters: the whole list, newest first, with the same pagination as `GET /conversions` (§9,
  `common/pagination.py`): `limit` (1–100, default 20), `start`; response `FileListOut {items, limit, first, next}`.
  Without a session: `200` with an empty list, no session is created.
- `id` (may repeat): those files, so `?id=<id>` is one file's metadata.
- `sha256` (hex SHA-256, any case, normalised to lower case; may repeat): the session's files with that content, so
  the frontend can skip an upload. Anything but 64 hex characters is `400 invalid_field` with target
  `{parameter, sha256}`.
- Filters combine with AND (OR within one filter). A request with `id` or `sha256` that matches none of the
  session's files is `404 not_found`, as for a missing single resource; another session's file, an expired one and
  a request without a session all look the same.
- Walks `files:owner:{owner}` (score `created_at`), which the file scripts already keep. A file past its
  `expires_at` is hidden but stays indexed until the scheduler's sweep releases it; an id whose hash is gone is
  dropped from the index by the walk.
- `operationId` `list_files`. `POST /files` still answers `Location: /api/v1/files/{id}`, the file's path for
  `/content` and `DELETE`.

### 2. `Content-Digest` on upload (#46)

- Optional request header on `POST /files` and on the one-shot `POST /conversions`, RFC 9530 dictionary syntax:
  `Content-Digest: sha-256=:<base64>:`. It covers the **file's bytes**, not the multipart body. (RFC 9530 defines it
  over the message content; for a multipart upload the frontend can only hash the file, and #46 asks for the file's
  hash. The OpenAPI description says so explicitly.)
- Members other than `sha-256` are ignored. A header with no `sha-256` member is ignored. A header that does not
  parse, or a `sha-256` value that is not 32 bytes of base64, is `400 invalid_field` with target `Content-Digest`.
- After the body is streamed and hashed, a different hash is `400 digest_mismatch` (new `ErrorCode`): the staged
  file is deleted, nothing is stored, no record is created.
- The check runs before `detect_format` and before `storage.save_file`.

### 3. CSRF header (#52)

- New pure ASGI middleware, after `RequestIdMiddleware` (so refusals carry the request id).
- It refuses a request when **all** hold: the method is not `GET`, `HEAD` or `OPTIONS`; the path starts with `/api/`;
  the request carries the `convertly_session` cookie; it has no `Authorization: Bearer` header (the only scheme
  `_credential` accepts; any other `Authorization` value does not exempt it); and it has no
  non-empty `X-Requested-With` header.
- Refusal: `403` with code `csrf_header_missing` (new `ErrorCode`, new `ApiError` subclass) in the standard error
  body, sent without reading the request body.
- The value of `X-Requested-With` is not checked. Its job is to force a CORS preflight for cross-origin requests;
  `SameSite=Strict` already stops most cross-site cookies, this covers same-site subdomains and older browsers.
- `POST /sessions` needs no exemption: it uses no cookie. The SSE routes are `GET`.
- CORS: `allow_headers=["*"]` already admits the header; no change.
- The frontend's `client.ts` sends `X-Requested-With: convertly` on every request (an `openapi-fetch` default
  header), so any future `POST`/`DELETE` call works without thinking about it.
- Every mutating route documents `403` in OpenAPI (added by the route list in `error_responses` or by
  `openapi.install`, builder's call).

### 4. OpenAPI polish (#45, #46)

- `operationId` = the route function's name, via `generate_unique_id_function` on the app. A test checks the ids
  are unique. Current names become: `health`, `ready`, `limits`, `formats`, `get_session`, `create_token_session`,
  `upload_file`, `find_files`, `get_file`, `download_file`, `delete_file`, `create_conversion`, `list_conversions`,
  `get_conversion`, `cancel_conversion`, `session_events`, `conversion_events`. Renaming a function later renames
  its id; that is accepted.
- Examples: every request and response model has at least one example (`json_schema_extra` /
  `Field(examples=...)`), and every documented error response has an example error body with its real code.
- Every operation documents `400`; every operation with a path parameter documents `404`; mutating operations
  document `403` (CSRF). A test walks `app.openapi()` and asserts these.
- `GET /files/{id}/content` documents: the `Range` and `If-None-Match` request headers; `200` and `206` with
  `Accept-Ranges`, `Content-Range` (206 only), `ETag`, `Content-Disposition`; `304`; `416` with the standard error
  body if Starlette's response allows it, otherwise as Starlette sends it (builder checks which).
- `docs/openapi.json` and `schema.d.ts` are regenerated (`make api-types`). The frontend uses `paths`, not
  `operations`, so the rename needs no frontend code change.

### 5. `ETag` and `304` on download (#46)

- `GET /files/{id}/content` sends a strong `ETag: "<sha256>"` (the blob's hash), replacing Starlette's
  stat-based one, so the tag is stable across blob rewrites and machines.
- `If-None-Match` matching that tag (weak comparison, a list, or `*`) answers `304` with `ETag` and no body. Starlette
  1.10's `FileResponse` does not do this itself, so the route checks it before building the response.
- Ownership and existence are checked first: another session's file is `404`, never `304`.
- `Cache-Control: private, no-cache`, so the browser keeps the file but always revalidates (a file can expire).
- Range and `If-Range` keep working with the new tag (`If-Range` is compared against the `ETag` header the
  response sends; builder verifies with a test).

### 6. Storage errors → `503` (#45)

- An `OSError` from storage while accepting an upload (staging write, `save_file`, `finish_save`) or before a
  download starts (`exists`, opening the file) answers `503` with code `storage_unavailable` (new `ErrorCode`,
  subclass of `ServiceUnavailableHttpError`) and the same `Retry-After` the Redis-down `503` sends
  (`RETRY_AFTER_SECONDS`, 5 s). (Decided during review: no separate value for storage.)
- `FileNotFoundError` for a blob that is gone is still `404`, as today.
- The upload's staged file is removed on that path, as for any other failure.
- Logged at `error` with the request id; the client sees no OS detail.

### 7. Result TTL from finish (#47)

- Every path that ends a conversion sets `expires_at = finished_at + FILE_TTL_SECONDS * 1000`: the worker's
  `SUCCEED` and `FINISH` calls, the scheduler's recovery `FINISH` (no worker), the dispatcher's `_fail` (also
  `FINISH`), and the API's `CANCEL` of a queued conversion. All of them build their arguments in
  `succeed_args` / `finish_args` / `cancel_args` (`core/infra/scripts.py`), which is where the value changes.
- The result file record (`kind="result"`, `tasks.py`) gets the same `expires_at`.
- The Lua scripts already take `expires_at` as an argument and `PEXPIREAT` with it. They now also `HSET` the new
  `expires_at` on `conv:{id}`, so `GET /conversions/{id}` reports it. The `HSET` runs **before** `emit`, because
  `emit_fn.lua` sets the event streams' expiry from the hash's `expires_at`. The `reuse:` key uses the same value.
- The owner index `convs:owner:{owner}` must keep a conversion listed as long as its hash lives. Today
  `create_conversion.lua` sets the index's `PEXPIREAT` from the submit-time `expires_at` (`GT`) and prunes entries
  whose `created_at` is older than `FILE_TTL`; a conversion that finishes late would drop out of the list while
  `GET /conversions/{id}` still finds it. Change (decided during review): `SUCCEED`, `FINISH` and `CANCEL` also take
  the index key, re-add the conversion's id to it (score `created_at`, since the index may have expired meanwhile)
  and set the index's expiry to the new `expires_at` (plainly when it has none, `GT` otherwise); the prune by
  `created_at` is removed, and the list walk (item 9) `ZREM`s ids whose `conv:{id}` hash is gone. The index stays
  bounded by session lifetime. A conversion still queued or running past `FILE_TTL` with no newer submit may be
  missing from the list until it finishes (accepted; stuck conversions are out of scope, see below).
- Until it finishes, `expires_at` keeps its submit-time value and is only reported: `conv:{id}` has no TTL before a
  finishing script runs, as today. Expiring or failing conversions that stay queued or running for too long is
  **not** in this spec (no scheduler path does it today; it belongs with stream C or #48).
- `docs/info/redis-keys.md` is updated where it describes `conv:{id}` expiry.

### 8. `trace` on a conversion (#48)

- `ConversionRecord.request_id` is already stored at submit and set as the worker's log context. `ConversionOut`
  gains `trace: str | None`: that request id. With it, a failed conversion's `errors` can be followed from the API
  log through the worker log.
- No new storage. `None` for conversions written before `request_id` existed.

### 9. List pagination and filters (#47)

- `GET /v1/conversions?start=<token>&limit=<n>&status=<s>&target=<fmt>`.
- `limit`: 1–100, default 20; out of range is `400 invalid_field`.
- `status`: one of `ConversionStatus` values, may repeat (`?status=failed&status=cancelled`); `target`: a format
  key, may repeat. Unknown values are `400 invalid_field`.
- Order: `created_at` descending, then id descending, stable while new conversions arrive.
- `start`: an opaque URL-safe token that encodes the position after the last item returned (its `created_at` and
  id). A token that does not decode is `400 invalid_field` with target `start`. No token is the first page.
- Response `ConversionListOut {items, limit, first, next, prev}`: hrefs (path + query) with the same filters and
  `limit`. `next` is `null` on the last page, `prev` on the first. Added on 2026-12-10 at the user's request: a `prev`
  token walks the index the other way from the newest item of the page; a `prev` page that reaches the top of the
  list is the first page itself (full, `prev: null`), so going back never ends on a short page. The same pagination
  serves `GET /files` (§1).
- Filtering happens while walking `convs:owner:{owner}` (the owner's sorted index) in chunks until `limit` items match or
  the index ends. The walk is bounded by the index size, which session expiry keeps small; no new index.
- Without a session: `200` with an empty list, `next: null`.

### 10. One-shot multipart submit (#47)

- `POST /v1/conversions` with `Content-Type: multipart/form-data` and parts:
  - `file` (required): the file, streamed and hashed like `POST /files`, same size limit and `Content-Digest`;
  - `targets` (required): one target, as a text part; repeating it with more than one value, or a JSON array with
    more than one, is `400 batch_not_supported`;
  - `options` (optional): a JSON object as text.
  Text parts may come before or after `file`; each is capped at 64 KiB (`400 malformed_body` past that). Unknown
  parts are ignored.
- It runs the same steps as `POST /files` followed by the JSON submit, inside one request: store (or dedup to) the
  session's file, then submit with that `file_id`. The response is the same `202` `ConversionOut` with
  `Location` and `Retry-After`.
- `Idempotency-Key` works as for JSON; the body hash for it is computed from `(sha256 of the file, targets,
  options)`, so a retry with the same file and fields returns the same conversion.
- If the submit step fails (unsupported target, bad options, `501 missing_tool`, ...), the uploaded file stays as a
  normal file of the session (it expires as usual) and the response is the submit's error. The client can find the
  file again with `GET /files?sha256=`. Options and target are validated before the upload when their parts come
  first; when they come after `file`, after it.
- The `multipart/form-data` request body is declared in OpenAPI next to `application/json` (via `openapi_extra`,
  like `POST /files`).
- The streaming reader in `files/uploads.py` is extended to collect small text parts alongside the `file` part;
  `POST /files` keeps ignoring them.

## Testing

Each item gets API tests in `src/backend/api/tests/` (the existing in-process style), at least:

- `?sha256=`: own file found; other session's identical file not found; no session; bad hex.
- Digest: match, mismatch (nothing stored, no blob), malformed, other algorithm only.
- CSRF: cookie + POST without header → 403 and no body read; with header → passes; bearer without header → passes;
  GET unaffected.
- OpenAPI: ids unique and as listed; every operation has `400`, path-param operations `404`, mutating `403`;
  examples present.
- Download: `ETag` is the hash; `If-None-Match` → `304`; other session → `404`; Range → `206` still works.
- Storage: `OSError` on save and on download → `503 storage_unavailable` with `Retry-After`.
- TTL: succeeded, failed, cancelled-while-queued and recovered conversions all expire `FILE_TTL` after
  `finished_at` (core/worker/scheduler tests for the scripts).
- `trace` equals the submit's `X-Request-ID`.
- Pagination: pages concatenate to the full list with no gaps or duplicates while new conversions are inserted;
  filters; bad token; limit bounds; a conversion submitted more than `FILE_TTL` ago that finished recently is
  still listed; ids whose hash is gone are skipped and removed from the index.
- One-shot: success; text parts before and after `file`; dedup to an existing file; submit failure keeps the file;
  idempotent retry; two targets → `400`.

`make check` passes; `make api-types` output is committed.

## Left to the builder

- Splitting into plans. Suggested: plan 1 = items 1–6 (files, CSRF, OpenAPI), plan 2 = items 7–10 (conversions),
  with the OpenAPI checks re-run at the end of plan 2 since it adds parameters and a request body.
- Exact class and module names for new errors and the middleware, within the existing domain layout.
- How the pagination token is encoded, as long as it is opaque and URL-safe.
- Whether `403` in OpenAPI is added per route or centrally.
- How `416` is documented, depending on what Starlette sends.
