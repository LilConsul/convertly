# Batches: zip input (plan 2) — what is left

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Draft | 2026-12-15 | 2026-12-15 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

The second half of [#51](https://github.com/LilConsul/convertly/issues/51): a batch made from one uploaded zip,
unpacked on a worker. Plan 1 ([batches from files](2026-12-15-batches-from-files.md), PR
[#121](https://github.com/LilConsul/convertly/pull/121)) built everything else. The design is already in the
spec: [batches design](../specs/2026-12-15-batches-design.md), sections "Creating a batch" (zip input and the
builder-check call), "Unpacking a zip (worker)", "Cancel", "Errors" and "Settings and limits".

This page is a placeholder so the work is not lost. It is not an implementation plan yet: before building, run
superpowers:writing-plans on the spec and replace this page with the real plan (same file name).

## Before you start

- **Merge PR #121 first.** Plan 2 builds on its names: `BatchRecord`, `BatchStatus.UNPACKING` (the enum value
  exists; nothing uses it yet), `create_batch.lua`, `RELEASE_HELD_FN`, `conversions.service.plan_item`, the
  scheduler's `batches` job, `ItemHttpError`.
- **Check the core-reuse rework.** After #121 was opened, the user asked to replace the API batch's own code with
  the existing core batch modules where they overlap (`engine/batch.py`: `_numbered`, `_fit_options`/`_validate`,
  `Skipped`/`Failed`; `engine/batch_events.py`: `Tally` and friends), without touching the CLI. That changes two
  things the spec says and plan 2 relies on:
  - archive clash names become `a-1.webp` (core `-N`), not `a (2).webp`;
  - an option that does not fit, a same-format pair or an unsupported pair is skipped or dropped as in the CLI,
    instead of refusing the batch. The unpack's per-entry errors (`unsupported`, `invalid_field`) should then use
    the same core outcomes (`Skipped`/`Failed` codes) rather than a vocabulary of their own.
  Read the spec as it stands after that rework, not as it was when this page was written.

## What is left

Nothing below exists in the code yet (checked on `yehor/batches-spec`: only `BatchStatus.UNPACKING` is there).

### API

- `BatchIn.archive_file_id` (exactly one of `file_ids`, `items`, `archive_file_id`). The file must be the
  session's, unexpired, format `zip`.
- Targets are checked only against the format registry (each target reachable from at least one format).
- Store `batch:{id}` with status `unpacking`, `source_archive`, `targets`/`options` (JSON, for the worker); pin the
  zip with the batch id as the pin member; kick `convertly.unpack` (payload: the batch id) straight onto
  `queue:fast`. It does not count against `MAX_ACTIVE_CONVERSIONS` and does not go through `pending:`.
- `BatchOut` gains `unpack_errors` (list of `{entry, target?, code, message}`).
- `DELETE` releases extracted files (`file:{id}` with this `batch`) that nothing pins any more
  (`RELEASE_FILE`); pinned ones are left to the expiry sweep.
- The archive keeps the folder path from the zip (`photos/a.webp`), clashes numbered as the core helper does.
- `/v1/limits` gains `max_zip_uncompressed_size` and `max_zip_ratio`.
- New `ErrorCode`s stored on the batch (not HTTP errors of the request): `zip_unsafe`, `zip_too_large`.

### Core

- A zip safety module (spec: `convertly_core.archive` or similar), reusable later by the CLI:
  - path rules: absolute paths, `..`, drive letters, backslash escapes → `zip_unsafe` (fatal for the batch);
  - symlinks and directories skipped (`skipped`); `__MACOSX/`, `.DS_Store`, `Thumbs.db` skipped silently;
  - limits before writing: usable entries × targets ≤ `MAX_BATCH_ITEMS`, declared total ≤
    `MAX_ZIP_UNCOMPRESSED_SIZE`, each entry's ratio ≤ `MAX_ZIP_RATIO` → `zip_too_large`;
  - real-size counting while extracting, aborting on a lying header.
- The item-building logic both the API and the worker need moves into a pure core function (each service does its
  own Redis reads). After the core-reuse rework this is likely the same lifted `_fit_options` logic.
- `FileRecord.batch: str | None` (an extracted entry belongs to its batch).
- Settings in `convertly_core.settings` and `.env.example`: `MAX_ZIP_UNCOMPRESSED_SIZE` (default
  `SESSION_STORAGE_QUOTA`), `MAX_ZIP_RATIO` (100).
- Keys/records: `batch:{id}` fields `source_archive`, `targets`, `options`, `unpack_errors`.

### Worker

- A second task name, `convertly.unpack`, on the fast workers:
  1. open the zip from storage, check the limits;
  2. per entry: path rules, then stream it into storage counting real bytes;
  3. each entry becomes `file:{id}` (kind `upload`, name = its path in the zip, `batch` set) via `TAKE_FILE_FN`;
     a storage-quota hit fails the remaining entries with `storage_quota_exceeded`, not the batch;
  4. detect each entry's format; per (entry, target) pair, plan the item; what cannot be planned goes into
     `unpack_errors`;
  5. create the items with the `create_batch` logic, status `unpacking` → `in_progress`; no usable entry → the
     batch fails.
- Idempotent on redelivery (taskiq idle reclaim): entry file ids derived from batch id + entry index,
  `TAKE_FILE_FN` skipped for an id that exists, item creation skipped once the batch is past `unpacking`.

### Scheduler

- The `batches` job fails a batch still `unpacking` after `QUEUE_TIMEOUT_SECONDS` with `timeout` (today it only
  skips `unpacking` batches).
- On finish, release the zip's pin.

### Docs

- `docs/info/redis-keys.md`: the new `batch:{id}` fields, `FileRecord.batch`, the unpack task, who pins the zip.
- `docs/info/browser-flow.md`: one line on zip input.
- `src/backend/AGENTS.md`: the core zip safety module and the worker's second task.

### Tests (acceptance from #51)

- A zip of 50 images converts into one archive of 50 WebPs; one corrupt image fails only its item.
- A zip-slip upload and a zip-bomb upload are refused with a clear error (`zip_unsafe`, `zip_too_large`).
- Hand-built malicious zips: zip-slip path, ratio bomb, lying size header, symlink.
- Redelivered unpack creates no duplicate files and charges the quota once.

## Also open from the PR #121 review (deferred minors)

- A released held item keeps its original `created_at`, so one released near `QUEUE_TIMEOUT_SECONDS` times out
  almost at once.
- `Idempotency-Key: batch:k` on a conversion collides with key `k` on a batch (spurious `409`).
- A reused item from an earlier batch shows that batch's `batch_id` on this batch's item pages.
- The streamed stored zip uses data descriptors; some Java/streaming unzippers refuse it. No test for a blob gone
  at `storage.open`.
- Items failed by the held timeout stay on `batch:{id}:held` until a release pops them.
