# Convertly: privacy

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-11 | 2026-12-19 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

What Convertly keeps about the files you convert and about you, for how long, and what it writes to its logs. The Redis side of it, key by key, is in [Redis keys](redis-keys.md). Durations below are the defaults; an operator can change them in `.env`.

## What is stored

- **Uploads and results.** The file contents, on the shared storage volume. Contents are stored once per distinct file (by their SHA-256), so two sessions that upload the same bytes share one copy on disk; neither can see the other's file.
- **File records** (`file:{id}`): the file name you uploaded, its size, format, SHA-256, kind (upload or result) and when it was created and expires. A file taken from a zip you sent as a batch is an upload of its own, named by its path in the zip (folders included) and tied to the batch.
- **Batch records** (`batch:{id}`): the batch's targets and options, its counts, and for a zip batch the zip's file id and the names of the entries that could not be unpacked, with why.
- **Conversion records** (`conv:{id}`): the source file id, source and target formats, converter, public options, status and progress, error messages (without storage paths), the request id and which worker ran it.
- **PDF passwords** are encrypted in Redis in the conversion record or, while a ZIP is unpacking, in its batch record with a key shared by the API and workers. Conversion options, API responses and queue messages omit the password.
- **Your session**: only the SHA-256 of the session token, with when it was created and last used. The token itself is never stored; it lives in your browser's `convertly_session` cookie (or with the script that asked for a bearer token).
- **Usage counters per session**: the bytes your files take (`quota:{owner}`) and your queued or running conversions (`convs:active:{owner}`), for the quotas in `GET /api/v1/limits`.
- **Share links** are not stored. A link is a signed token that names the result and its expiry; it works until it expires (`SHARE_LINK_TTL_SECONDS`, 10 minutes, never past the result's own expiry) or until the result is deleted. It cannot be revoked otherwise.

## How long

| What | Kept for |
|:--|:--|
| Uploads, results, file and conversion records | `FILE_TTL_SECONDS` (24 hours) after upload, or after the conversion finished; or until you delete the file. File contents leave the disk once no file record refers to them. |
| Session | 7 days (`SESSION_TTL_SECONDS`) from its last use; every request renews it. |
| Result reuse (`reuse:{owner}:{hash}`) | As long as the result. Within a session, the same file, target and public options can reuse a finished conversion submitted without a password. |
| PDF passwords (`conv:{id}` → `sealed_secrets`) | Kept while the conversion is queued, running or retried. A ZIP batch's copy is removed when unpacking ends. Success, failure (including queue timeout) and cancellation remove the field. Encrypted copies can remain in Redis persistence files or backups until those copies are replaced or removed. |
| Rate-limit counters | One minute (the rest of the current window). |

## Metadata in converted files

The image converters strip metadata by default: `image` (PNG, JPEG, JPEG 2000, GIF, BMP, TIFF and WebP in; PNG, JPEG, GIF, BMP and TIFF out), `webp` (the same in; WebP out) and `image_to_pdf` (the same in; PDF out). They leave out EXIF, such as camera details and GPS position, and comments; `image_to_pdf` also leaves out a JPEG's XMP and IPTC, and anything appended after its image data. Their `strip_metadata` option set to `false` keeps the EXIF in PNG, JPEG, TIFF and WebP output, and copies a JPEG or JPEG 2000 into the PDF whole. The colour profile is kept: it is colour data, not metadata. No other converter claims to strip metadata.

## What is logged

- **API access log** (uvicorn): client IP, method, path and status of each request. The token in a share link's path (`/api/v1/shared/{token}`) is replaced by `***`. Scrapes of `/metrics` and health probes are not logged.
- **Application logs** (API, worker, scheduler): each line carries the request id, so one request can be followed from the API to the worker. They name files and conversions by id. They never contain session tokens, share tokens, `Authorization` or `Cookie` values, or file names; a test captures the API's logs while a file is uploaded, converted (the worker step is faked), shared and downloaded and checks them; the worker's and the scheduler's log calls were audited by hand.
- **nginx access log**: the client IP, time, method, path, protocol, status, response size, referrer, user agent and request id. The token in a share link's path is replaced by `***` (`/api/v1/shared/***`). The client IP is the address that connected to nginx; a client-sent `X-Forwarded-For` is ignored.
- **nginx error log**: rate-limit refusals (with the client IP and request line) for every route except share links, whose refusals are not logged. nginx cannot mask its error log, so a line about the API failing to answer a share-link download (`connect() failed`, `upstream timed out`) still holds that link's token; keep error-log retention short (see [Deploy with TLS](../howto/deploy-tls.md)).
- **Format** (`LOG_FORMAT`): text lines by default; JSON in the production stack, one object per line with exactly these fields: `time`, `level`, `logger`, `message`, `service` (`api`, `worker`, `scheduler`), `request_id`, `conversion_id`, `exc_info` (a traceback, when there is one) and, on access lines, `http` (`client`, `method`, `path` with the share token masked, `version`, `status`). The message is the same text as in the text format; nothing else from a log call is written.
- **Metrics** (`/metrics`, internal only): counts and timings per converter, queue, status and error code. They hold no ids, names, IPs or session data.
- Logs go to the containers' standard output; how long they are kept depends on the Docker logging setup of the host, not on Convertly.

## IP addresses

Client IPs are kept only in the logs above and in the rate-limit counters, whose Redis key names hold the IP (an IPv6 address as its `/64`) for at most one minute. They are not written to any file, conversion or session record.
