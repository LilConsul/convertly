# `--replace` Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-13 | 2026-12-13 | [Denys Shevchenko](https://github.com/LilConsul) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `convertly convert --replace` converts files in place and moves each original to the system trash, never deleting it.

**Architecture:** Core plans in-place items (`plan_batch(..., in_place=True)`): same-format files are not skipped and their output is the input's own path. The CLI runs them, writing a same-format result to a hidden staging name. After each success, the parent process moves the original to the trash and puts the staged result in its place. `--replace` always takes the batch path, so one file is a batch of one.

**Tech Stack:** Python 3.14, Click/rich-click, Rich, `send2trash`, pytest.

**Spec:** `docs/superpowers/specs/2026-12-13-cli-replace-design.md` (builds on `docs/superpowers/specs/2026-12-10-cli-batch-design.md`).

## Global Constraints

- `send2trash` is a dependency of `cli` only, pinned with `==` to the locked version; core never imports it.
- The original is never deleted. It is moved to the trash only after its item's output is written, and never for a skipped, failed or not-started item.
- R10 holds for every other file: an output never replaces another input. The only path `--replace` writes over is the item's own original, after that original is in the trash.
- `--replace` with `-o` or `--name` is a usage error, exit 2.
- Plain output is ASCII only. Exit codes are unchanged (0 / 2 / 4 / 130).
- Builder's call recorded here: `--replace` always runs the batch flow, so a single file gets batch-style output ("1 converted · 1 original moved to trash").
- Commits use `feat(be)`, `fix(be)`, `test(be)` or `docs(be)`, a body ending `Refs #41`, no attribution lines and never `--no-verify`.

## Review Focus

1. The trash move fails (no trash on the drive, permission denied, file locked): both files stay, the item fails with a message naming the original (and the staged file for the same format), and the run exits 4. Tests: Task 2.
2. Ctrl+C or `--fail-fast` while items are running: no original of an unfinished item is trashed. Tests: Task 2.
3. A staged same-format file (`.photo.jpg.convertly-replace`) left behind by a crash is never picked up as an input by a later batch. Hidden files are already skipped; test in Task 3.
4. `a.png` and `a.jpg` are both inputs with `-t jpg --replace`: `a.jpg` is re-encoded in place and `a.png` becomes `a-1.jpg` (R10). Both originals go to the trash and no file is overwritten. Test: Task 1.
5. `--skip-existing` with an existing `a.jpg` that is not an input: `a.png` is skipped and stays where it is. Test: Task 3.

---

### Task 1: Core plans in-place items

**Files:**
- Modify: `src/backend/core/convertly_core/engine/batch.py`
- Modify: `src/backend/core/convertly_core/engine/batch_events.py`
- Test: `src/backend/core/tests/engine/test_batch_plan.py`, `src/backend/core/tests/engine/test_batch_events.py`

**Interfaces:**
- Produces:
  - `plan_batch(..., in_place: bool = False)`, keyword-only, last parameter.
  - `BatchItem.in_place: bool`, True for every planned item when `in_place`, set by `_item` (default False).
  - `ItemFinished.trashed: bool = False`, a new event field.
  - `BatchPlan.in_place: bool = False`.

- [ ] **Step 1: Write the failing tests** in `test_batch_plan.py`:
  - `test_in_place_keeps_same_format_items`: `a.png` with target `png` and `in_place=True` has `outcome is None`, `output == a.png` (same path) and `in_place is True`. Without `in_place` it is still `Skipped("same_format", ...)`.
  - `test_in_place_other_format_goes_next_to_input`: `a.png` with target `jpg` and `in_place=True` gives `output == a.jpg` next to it, with `in_place is True`.
  - `test_in_place_numbers_around_other_inputs`: inputs `a.png` and `a.jpg`, target `jpg`, `in_place=True`. `a.jpg` has output `a.jpg`; `a.png` has output `a-1.jpg` with `renamed_from == a.jpg`.
  - `test_in_place_existing_policy_ignores_own_input`: with `existing="fail"`, a same-format in-place item is not failed as `output_exists`, even though its output (itself) exists.
  - `test_in_place_existing_output_of_other_format_follows_policy`: `a.png`, with `a.jpg` on disk and not an input, target `jpg`. `existing="skip"` gives `Skipped("exists", ...)` and `existing="fail"` gives `Failed("output_exists", ...)`.

  In `test_batch_events.py`: `test_item_finished_trashed_defaults_false`, plus a round trip through `model_dump(mode="json")` that contains `"trashed": False`.
- [ ] **Step 2: Run them.** `uv run pytest core/tests/engine/test_batch_plan.py core/tests/engine/test_batch_events.py -q -n0 --no-cov`. Expected: the new tests FAIL (unknown keyword `in_place`, or no attribute `trashed`).
- [ ] **Step 3: Implement.**
  - `_classify` takes `in_place: bool`. A same-format input looks up `registry.find(read, target)`, which exists for re-encodable formats. If it is not re-encodable, keep `Skipped("same_format", ...)`.
  - `_name_outputs` takes `in_place`. When an in-place item's planned path is its own input's key, the item keeps that path: it does not go through `claimed`, but it stays in `blocked`.
  - `_apply_existing` returns the item unchanged when `item.output == item.src`.
  - `plan_batch` sets `BatchPlan(target, items, in_place=in_place)`.
  - Update the `Skipped` docstring and the module docstring, and add the field to `core-architecture.md`'s batch paragraph.
- [ ] **Step 4: Run the tests.** Same command; expected PASS. Then `uv run pytest core -q --no-cov`: all pass.
- [ ] **Step 5: Commit.** `feat(be): plan in-place items for --replace`.

### Task 2: The runner converts in place and trashes originals

**Files:**
- Create: `src/backend/cli/convertly_cli/convert/trash.py`
- Modify: `src/backend/cli/convertly_cli/convert/runner.py`, `src/backend/cli/pyproject.toml`, `src/backend/uv.lock`
- Test: `src/backend/cli/tests/convert/test_trash.py`, `src/backend/cli/tests/convert/test_runner.py`

**Interfaces:**
- Consumes: `BatchItem.in_place`, `BatchPlan.in_place`, `ItemFinished.trashed` (Task 1).
- Produces:
  - `trash.move_to_trash(path: Path) -> None`: wraps `send2trash.send2trash(str(path))` and re-raises any failure as `OSError` with the path in the message. Tests monkeypatch it.
  - `trash.staging_path(original: Path) -> Path`: `original.with_name(f".{original.name}.convertly-replace")`.
  - `trash.replace_original(src: Path, output: Path) -> Path`: moves `src` to the trash; if `output` is `staging_path(src)`, renames it to `src` with `os.replace`; returns the final path.
  - `ItemTask.in_place: bool`.

- [ ] **Step 1: Add the dependency.** `uv add --package convertly-cli send2trash`, then change the `>=` to `==` in `cli/pyproject.toml`.
- [ ] **Step 2: Write the failing tests.** Use a fixture that monkeypatches `trash.move_to_trash` to move files into `tmp_path / "trash"` and records each call.
  - `test_trash.py`:
    - `test_replace_original_other_format`: the src moves to the trash; the output is unchanged and returned.
    - `test_replace_original_same_format`: the src moves to the trash; the staged file is renamed to the src path; returns the src path, and its content is the staged content.
    - `test_trash_failure_keeps_both`: `move_to_trash` raises `OSError`; `replace_original` raises `OSError`; the src and the staged file both still exist.
  - `test_runner.py`, with real PNGs as in the existing runner tests:
    - `test_in_place_other_format_trashes_original`: plan `a.png -> jpg, in_place=True`. `ItemFinished` has `status="converted"`, `trashed=True` and `output == a.jpg`; `a.png` is in the fake trash.
    - `test_in_place_same_format_takes_the_name`: `a.png -> png`. The output is `a.png`, re-encoded (its bytes differ from the original's); the original is in the trash; no `.a.png.convertly-replace` is left.
    - `test_in_place_trash_failure_fails_item`: `move_to_trash` raises. The item has `status="failed"`, `code="trash_failed"`, a message containing `"could not move a.png to the trash"`, and `trashed=False`; both files exist. Same for the same format, where the message names the staged file.
    - `test_in_place_failed_conversion_keeps_original`: a corrupt `b.png` fails and is not trashed.
    - `test_in_place_interrupt_trashes_nothing_unfinished`: reuse the existing interrupt harness. Items reported `not_started` keep their originals.
    - `test_in_place_fail_fast_keeps_later_originals`.
    - Run the other-format test once with `jobs=1` and once with the thread stand-in pool.
- [ ] **Step 3: Run them.** `uv run pytest cli/tests/convert/test_trash.py cli/tests/convert/test_runner.py -q -n0 --no-cov`. Expected: the new tests FAIL.
- [ ] **Step 4: Implement.**
  - `trash.py` as in the Interfaces block.
  - `ItemTask.in_place` comes from the item.
  - In `_run_item`, an in-place item whose `output == src` converts with `name=staging_path(src).name` and `overwrite=True`.
  - In `_Batch.finish`, which runs in the parent on one thread: after `keep_times` and only for a successful in-place result, call `replace_original`. On `OSError`, return a failed `ItemResult` with code `trash_failed` and message `f"converted, but could not move {src.name} to the trash: {exc}"`. For the same format, add `f" (result kept as {staged.name})"`.
  - `_finished` sets `trashed=True` when the in-place step succeeded.
- [ ] **Step 5: Run the tests.** Same command, PASS; then `uv run pytest cli -q --no-cov`, PASS; then `uv run ruff check . && uv run ty check`, clean.
- [ ] **Step 6: Commit.** `feat(be): move originals to the trash after in-place conversion`.

### Task 3: The `--replace` flag, output and docs

**Files:**
- Modify:
  - `src/backend/cli/convertly_cli/convert/command.py`, `convert/inputs.py` (`is_batch`), `convert/batch.py` (`BatchRequest`), `convert/batch_output.py`
  - `README.md`, `src/backend/AGENTS.md` (the `runner.py` row and a new `trash.py` row), `docs/info/core-architecture.md`
- Test: `src/backend/cli/tests/convert/test_batch.py`, `src/backend/cli/tests/convert/test_batch_output.py`, `src/backend/cli/tests/convert/test_inputs.py`

**Interfaces:**
- Consumes: `plan_batch(..., in_place=)`, `ItemFinished.trashed`, the runner (Tasks 1–2).
- Produces:
  - Click flag `--replace` (parameter `replace: bool`), with the help text "Convert in place; each original goes to the trash, never deleted."
  - `is_batch(files, *, recursive, replace=False)`.
  - `BatchRequest.replace: bool`.

- [ ] **Step 1: Write the failing tests** in `test_batch.py`. Monkeypatch `trash.move_to_trash` to a fake trash folder, as in Task 2.
  - `test_replace_single_file_other_format`: `a.png -t jpg --replace` exits 0; `a.jpg` exists; `a.png` is in the fake trash; stdout contains `1 original moved to trash` (plain output).
  - `test_replace_same_format_batch`: `"*.png" -t png --quality 50 --replace` re-encodes both files in place; nothing is skipped as `same_format`; both originals are in the trash.
  - `test_replace_with_output_dir_is_usage_error` and `test_replace_with_name_is_usage_error`: exit 2, nothing converted, nothing trashed.
  - `test_replace_skip_existing_keeps_original`: `a.jpg` exists and is not an input; `a.png -t jpg --replace --skip-existing` keeps `a.png` and exits 0.
  - `test_replace_dry_run_trashes_nothing`: the plain line ends with `(original to trash)`; the files are unchanged; nothing is in the trash.
  - `test_replace_json_items_have_trashed`: `--json` items carry `"trashed": true`.
  - `test_replace_trash_failure_exits_4`.
  - `test_staging_file_is_not_an_input`: `.a.png.convertly-replace` in the folder is not expanded with `-r`.

  In `test_batch_output.py`: `test_summary_counts_trashed` for rich and plain (`· 2 originals moved to trash`, singular for 1); no trash text when none were trashed.
- [ ] **Step 2: Run them.** `uv run pytest cli/tests/convert/test_batch.py cli/tests/convert/test_batch_output.py -q -n0 --no-cov`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
  - Add the flag, and the `-o` / `--name` exclusivity check as a usage error next to the existing-output flags check.
  - `is_batch` returns True when `replace` is set; pass it from the prescan.
  - `BatchRequest.replace` goes to `plan_batch(in_place=request.replace)`.
  - `batch_output`: the summary appends the trashed count from `ItemFinished.trashed`; `print_plan` appends `(original to trash)` for `item.in_place`, and the dry-run JSON gets `"in_place": true`.
  - Update the README batch section, the `AGENTS.md` rows and `core-architecture.md` (Updated date 2026-12-13).
- [ ] **Step 4: Run the tests.** Same command, PASS. Then from the repo root, `make check` exits 0.
- [ ] **Step 5: Commit.** `feat(be): add --replace to convert`.
