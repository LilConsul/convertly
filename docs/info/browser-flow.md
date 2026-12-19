# Convertly: browser flow

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-10 | 2026-12-19 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

How the frontend talks to the API, from opening the page to downloading a result. Every path is under `/api/v1`. The contract itself is [`docs/openapi.json`](../openapi.json); this page shows the order of the calls and why.

## Contents

1. [Rules for every request](#1-rules-for-every-request)
2. [The whole flow](#2-the-whole-flow)
3. [Steps](#3-steps)
4. [Errors the UI should handle](#4-errors-the-ui-should-handle)

## 1. Rules for every request

- **Session is the cookie.** The browser never handles tokens. `GET /session` sets the `convertly_session` cookie; `POST /sessions` (bearer token) is for the CLI and scripts only.
- **CSRF header.** Every `POST` / `DELETE` sent with the cookie must carry `X-Requested-With` (any value), or the API answers `403 csrf_header_missing`. `client.ts` already sends `X-Requested-With: convertly` on every request.
- **Everything is private to the session.** Another session's file or conversion is a plain `404`, the same as a missing one.
- **Files and results expire** after `FILE_TTL_SECONDS` (`expires_at` on every file and conversion).

## 2. The whole flow

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant FE as Frontend (browser)
    participant API as API /api/v1
    participant W as Worker (via Redis)

    rect rgba(127,127,127,0.08)
    Note over FE,API: App start
    FE->>API: GET /session
    API-->>FE: 200 {expires_at} + Set-Cookie convertly_session
    par
        FE->>API: GET /limits
        API-->>FE: 200 {max_upload_size, file_ttl_seconds}
    and
        FE->>API: GET /formats
        API-->>FE: 200 source formats → targets (available, reason)
    and
        FE->>API: GET /events (EventSource, stays open)
        API-->>FE: event: snapshot {items: [conversions]}
    end
    end

    rect rgba(127,127,127,0.08)
    Note over U,API: Pick a file: hash first, upload only if needed
    U->>FE: drops / picks a file
    FE->>FE: size > max_upload_size? → refuse locally, no request
    FE->>FE: SHA-256 of the file bytes (Web Crypto, in a worker)
    FE->>API: GET /files?sha256={hex}
    alt the session already has this content
        API-->>FE: 200 {items: [FileOut]}
        Note over FE: reuse items[0].id, skip the upload
    else not found
        API-->>FE: 404 not_found
        FE->>API: POST /files (multipart, part "file")<br/>Content-Digest: sha-256=:{base64}:<br/>X-Requested-With: convertly
        Note over FE: upload progress = XHR upload.onprogress (not in SSE)
        alt stored
            API-->>FE: 201 FileOut {id, name, size, format, category, expires_at}<br/>Location: /api/v1/files/{id}
        else this session already uploaded it meanwhile (other tab)
            API-->>FE: 200 FileOut (this session's existing file)
        else refused
            API-->>FE: 400 digest_mismatch / 413 input_too_large / 503 storage_unavailable ...
        end
    end
    end

    rect rgba(127,127,127,0.08)
    Note over U,W: Convert: as many conversions per file_id as the user wants
    FE->>FE: targets for file.format from /formats (only available ones)
    U->>FE: picks a target (+ options)
    FE->>API: POST /conversions {file_id, targets: [target], options}<br/>Idempotency-Key: {uuid per click}
    API-->>FE: 202 ConversionOut {id, status: not_started, queue}<br/>Location, Retry-After: 1
    API-)W: job queued (fast or slow queue)
    W--)API: progress (stage, step, percent)
    API--)FE: SSE event: progress {conversion_id, stage, percent, queue_position}
    W--)API: finished
    API--)FE: SSE event: done {conversion_id, status, result | errors}
    opt SSE not available
        loop every Retry-After seconds until finished
            FE->>API: GET /conversions/{id}
            API-->>FE: 200 ConversionOut {status, progress, result}
        end
    end
    end

    rect rgba(127,127,127,0.08)
    Note over U,API: Download / clean up
    U->>FE: clicks Download
    FE->>API: GET /files/{result.file_id}/content
    API-->>FE: 200 attachment (ETag = sha256) / 304 if cached
    opt cancel a running conversion
        FE->>API: DELETE /conversions/{id}
        API-->>FE: 200 cancelled now / 202 cancel requested (wait for done)
    end
    opt delete a file
        FE->>API: DELETE /files/{id}
        API-->>FE: 204 / 409 file_in_use (a conversion still uses it)
    end
    end
```

## 3. Steps

### App start

1. `GET /session` **once, before anything else**: it creates the session and its cookie. Parallel first requests without it could each create a session.
2. Then in parallel: `GET /limits` (upload size, TTL), `GET /formats` (what converts to what, and whether a worker can run it now) and `GET /events`, one `EventSource` for the whole session. Its first event, `snapshot`, holds the session's conversions (newest 100), so the page can redraw after a reload. `EventSource` reconnects by itself and resumes with `Last-Event-ID`.
3. Lists for a "history" screen: `GET /files` and `GET /conversions`, paginated with `limit` and the `next` / `prev` links.

### Pick a file: hash before upload

1. Check `file.size` against `max_upload_size` locally: no request for a file that would be refused.
2. Hash the file's bytes with SHA-256 in the browser (Web Crypto; for large files hash in a Web Worker so the UI stays responsive).
3. `GET /files?sha256=<64 hex>`:
   - `200`: the session already has this content. Take `items[0].id` and skip the upload.
   - `404`: upload it.
4. `POST /files`, `multipart/form-data` with one part named `file`, plus `Content-Digest: sha-256=:<base64 of the same digest>:`. The server hashes what it received and refuses a corrupted upload with `400 digest_mismatch`, storing nothing. Answer: `201` new file, or `200` if this session uploaded the same content meanwhile (another tab). Dedup is per session: another session with the same content changes nothing, this one still gets `201` and its own file id (the blob on disk is shared, which the API never shows). Either way you get `FileOut` with the `id` and the detected `format`.
5. Upload progress comes from the browser (`XMLHttpRequest.upload.onprogress`); the SSE stream does not report it.

The hash check only saves bandwidth. It is never needed for correctness: uploading the same content twice returns the same file.

### Convert

1. Show only targets of `file.format` that `/formats` marks `available`. An unavailable one carries a `reason` (no worker has the tool).
2. `POST /conversions` with `{file_id, targets: [one target], options}`. One target per request; more answer `400 batch_not_supported`, whose message points to `POST /batches`. For requests without credentials, send a fresh `Idempotency-Key` per user action so a retried request (network error) does not queue a second conversion.
3. `202` with `ConversionOut` (`status: not_started`, its queue and position). The same `file_id` can be converted to any number of targets, each its own conversion.
4. Follow progress on the session's `GET /events` stream (`progress`, then `done`), or one conversion's `GET /conversions/{id}/events`. Without SSE, poll `GET /conversions/{id}` every `Retry-After` seconds.
5. Once `status` is `succeeded`, `result.file_id` is the converted file, a normal file of the session (it can be converted again). `failed` carries `errors`.

Several files, or several targets, go through `POST /batches` instead (`{file_ids, targets, options}`, or `items` with their own `targets` and `options`): one item per file and target, every item planned before anything is queued, by the CLI's batch rules: an option applies where it fits, a pair that needs no conversion or has none is listed in `skipped`, and one no worker can run in `failed`, instead of refusing the batch. Items beyond the session's free active slots wait as `held` and start as slots free up; a session may have `MAX_OPEN_BATCHES` unfinished batches (`429 open_batches_limit` over it), a zip batch included while it unpacks. `GET /batches/{id}` and `GET /batches/{id}/events` report the counts and a combined percent; each item's own progress is on `GET /events`, tagged with `batch_id`. Once the batch ends, `archive` links one zip of every succeeded result (generated on the fly: no `ETag`, no `Range`). `DELETE /batches/{id}` cancels what has not finished. A zip file can also be batch input (`archive_file_id` instead of `file_ids`): the batch starts as `unpacking` while a worker extracts and converts the entries; this is API-only for now (the web UI keeps its single-file flow).

`GET /api/v1/converters/pdf_unlock` describes the optional password as a write-only input. The flat `/formats` catalog omits it. For a locked PDF, send `options.password` with the conversion request.

For password-protected PDFs in a batch, set `options.password` on the batch or on an item. PDF to PDF unlocks the file when a password is supplied. For ZIP batches, the password applies to the PDFs inside the archive.

Conversions and batches that use a password ignore `Idempotency-Key`. Retrying one creates a new submission, even with the same key and password.

The API validates converter options before checking the key. If you reuse a key and change an option to an invalid value, you can get `400 invalid_options` before the API checks for a `409 idempotency_key_reused` conflict.

### Download and clean up

- `GET /files/{id}/content` downloads any of the session's files, uploads or results; always an attachment. The `ETag` is the content hash, so a repeat download answers `304`.
- `DELETE /conversions/{id}`: `200` when cancelled at once (it was queued) or already finished, `202` when the worker still has to stop it (wait for `done` with `cancelled`).
- `DELETE /files/{id}`: `204`, or `409 file_in_use` while a queued or running conversion uses it.

## 4. Errors the UI should handle

Every error has the standard body (`status_code`, `trace`, and `errors[]` with `code`, `message`, `target`). The ones a user can hit:

| When | Status / code | What the UI does |
|:--|:--|:--|
| Any call | `403 csrf_header_missing` | Bug in the client: the header is missing |
| Any call | `401 session_expired` | Call `GET /session` again; the session's files are gone |
| Upload | `413 input_too_large` | Show the limit from `/limits` |
| Upload | `400 digest_mismatch` | Upload got corrupted: retry it |
| Upload | `415 invalid_input` | The content is not a format we know |
| Upload / download | `503 storage_unavailable` | Retry after `Retry-After` |
| Submit | `400 unsupported`, `400 invalid_options` | Target or options not valid for this file |
| Submit | `501 missing_tool` | No worker can run this converter now |
| Submit | `404 not_found` | The file expired or was deleted: upload again |
| Submit | `409 idempotency_key_reused` / `409 request_in_progress` | Same key with a different body, or the first request is still running |
