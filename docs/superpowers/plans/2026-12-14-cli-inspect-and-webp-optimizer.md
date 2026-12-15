# CLI inspect commands and the WebP optimizer: implementation plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-14 | 2026-12-14 | [Denys Shevchenko](https://github.com/LilConsul) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship #23 (a WebP converter that finds the smallest WebP still at SSIM ≥ `min_ssim`, with a savings report in the CLI and the API) and #42 (`convertly info`, `compare`, `doctor`, `docs`, `benchmark`) in one PR.

**Architecture:** Core gets a NumPy SSIM and plain search functions in `convertly_core/optimize/`, a `WebpConverter`, and a `WebpReport` that flows converter → engine → CLI and worker → Redis → API. Core also gets a `Program` requirement and a `describe_file` hook. The CLI gets one package per new command, each reading only the registry, the catalog and the core functions.

**Tech Stack:** Python 3.14, uv workspace, Pillow, NumPy (new, in the `image` extra), Click + rich-click, FastAPI, Redis Lua scripts, pytest.

**Spec:** [`docs/superpowers/specs/2026-12-14-cli-inspect-and-webp-optimizer-design.md`](../specs/2026-12-14-cli-inspect-and-webp-optimizer-design.md)

Branch: `feat/cli-inspect-webp-optimizer` (already created, the spec is committed). All commands run from `src/backend` unless noted. `uv run pytest <path>` runs tests, `make check` from the repo root runs everything.

## Global Constraints

- No scikit-image or scipy: `numpy` is the only new dependency, added to the `image` extra of `convertly-core` (`uv add --package convertly-core --optional image numpy`, pinned `==` like the others).
- SSIM: Wang et al. 2004, 11×11 Gaussian window, σ = 1.5, K1 = 0.01, K2 = 0.03, on 8-bit luminance (`L`).
- `default_min_ssim = 0.97` in `CoreSettings` **and** `CONVERTLY_DEFAULT_MIN_SSIM` in `.env.example`.
- `Ssim = Annotated[float, Field(ge=0.5, le=1.0)]`.
- WebP search encodes use `method=4`; the final encode uses `method=6`.
- No format, converter or tool list is hard-coded in the CLI.
- Every new command supports rich, plain and `--json`, the existing exit codes, and gets a `docs/cli/` page with the standard header (Status `Current`, empty Created/Updated, Owner as in `docs/cli/README.md`), listed in the command table of `docs/cli/README.md`.
- `docs/openapi.json` and `src/frontend/src/lib/api/schema.d.ts` are regenerated with `make api-types`, never edited.
- Commits: Conventional Commits, scope `be` (or `shared` for the API task), body says why, `Refs #23` / `Refs #42`. Never `--no-verify`; re-stage after hooks that fix files.
- LF line endings, UTF-8.
- Tab completion picks the new commands up from the Click app. Bump `SCHEMA` in `cli/convertly_cli/completion/cache.py` only if a task changes the catalog's shape (see `docs/info/completion-cache.md`, section 8).

## Review Focus

1. **An animated GIF to WebP** keeps every frame, per-frame timing and loop, and its report's SSIM is the worst frame's. Pinned in Task 4.
2. **A transparent PNG** keeps its alpha, and pixels that are fully transparent in both images do not lower the score. Pinned in Tasks 1 and 4.
3. **A tiny or already-optimal input (webp→webp)** never fails: the output may be larger, and the report shows a negative `saved_percent`. Pinned in Task 4.
4. **`--target-size` below what quality 1 reaches** fails with exit 2 and a message naming the smallest size reached, not a crash or a silently oversized file. Pinned in Tasks 3 and 5.
5. **`info` on a file whose extension lies** (`photo.png` that is really JPEG) shows the content format and a warning, and **`info` on an unreadable or empty file** reports it with exit 3 instead of a traceback. Pinned in Task 9.

---

### Task 1: SSIM in core

**Files:**
- Create: `core/convertly_core/optimize/__init__.py`, `core/convertly_core/optimize/ssim.py`
- Modify: `core/pyproject.toml` (numpy in `image`), `uv.lock`
- Test: `core/tests/optimize/test_ssim.py`

**Interfaces:**
- Produces:
  - `ssim(a: Image.Image, b: Image.Image) -> float`: same size required (`ValueError` otherwise). Both are composited onto the same white background when either has alpha, then converted to `L` and scored.
  - `ssim_frames(a: Sequence[Image.Image], b: Sequence[Image.Image]) -> float`: the minimum of `ssim` over paired frames (`ValueError` if the counts differ).

- [ ] **Step 1: Add numpy.** Run `uv add --package convertly-core --optional image numpy`. Expected: `core/pyproject.toml` lists `numpy==<x>` under `image`, `uv.lock` updated.
- [ ] **Step 2: Write the failing tests** in `core/tests/optimize/test_ssim.py`:

```python
def test_identical_images_score_one(): assert ssim(img, img.copy()) == pytest.approx(1.0)
def test_symmetric(): assert ssim(a, b) == pytest.approx(ssim(b, a))
def test_noise_scores_lower_than_blur():  # seeded noise σ=25 vs GaussianBlur(1) on the same 128x128 gradient+shapes image
    assert ssim(ref, noisy) < ssim(ref, blurred) < 1.0
def test_known_value_constant_offset():  # flat 64x64 L=100 vs L=110: luminance term only
    # l = (2*100*110 + C1) / (100**2 + 110**2 + C1), C1 = (0.01*255)**2; contrast/structure = 1
    assert ssim(a, b) == pytest.approx(expected, abs=1e-4)
def test_transparent_pixels_do_not_count():  # RGBA, alpha 0 region painted red in a, blue in b
    assert ssim(a, b) == pytest.approx(1.0)
def test_size_mismatch_raises(): with pytest.raises(ValueError): ssim(Image.new("L", (8, 8)), Image.new("L", (9, 8)))
def test_frames_take_the_worst(): assert ssim_frames([a, a], [a, noisy]) == pytest.approx(ssim(a, noisy))
```

- [ ] **Step 3: Run** `uv run pytest core/tests/optimize/test_ssim.py -v`. Expected: FAIL (module missing).
- [ ] **Step 4: Implement `ssim.py`.** The Gaussian filter is separable: build the normalised 1-D kernel (11 taps, σ 1.5), convolve rows then columns over `float64` arrays (`np.apply_along_axis` is too slow; use `np.convolve` per axis via a sliding-window sum or `numpy.lib.stride_tricks.sliding_window_view`), "valid" region only. Mean SSIM over the map. Images smaller than 11 px on a side: shrink the window to the smaller side (odd), so tiny inputs still score.
- [ ] **Step 5: Run** the tests. Expected: PASS.
- [ ] **Step 6: Commit** `feat(be): add an ssim score for images` (`Refs #23`).

### Task 2: Converter reports through the engine

**Files:**
- Modify: `core/convertly_core/framework/models.py`, `core/convertly_core/engine/conversion.py`, `core/convertly_core/engine/batch_events.py`, `core/convertly_core/engine/batch.py`, `core/convertly_core/framework/options.py`, `core/convertly_core/core_settings.py`, `.env.example` (repo root), `core/convertly_core/framework/__init__.py` (export)
- Test: `core/tests/framework/test_models.py`, `core/tests/engine/` (the existing conversion and batch test files), `core/tests/test_settings.py`

**Interfaces:**
- Produces:
  - `WebpReport(BaseModel)`: `kind: Literal["webp"] = "webp"`, `original_size: ByteSize`, `new_size: ByteSize`, `mode: Literal["lossy", "lossless"]`, `quality: int | MISSING = MISSING`, `ssim: float`, `@computed_field saved_percent: float` (= `round((1 - new/original) * 100, 1)`, negative when bigger, `0.0` when `original_size == 0`), `def describe(self) -> str` → `"lossy, quality 78, SSIM 0.973"` / `"lossless, SSIM 1.000"`.
  - `Report = WebpReport`, a plain alias for now: pydantic rejects a discriminator on a single type. The second report (PDF fidelity) turns it into `Annotated[WebpReport | FidelityReport, Field(discriminator="kind")]`; `kind` is already in the schema for that.
  - `ConverterOutput.report: Report | None = None`; `ConversionResult.report: Report | None` (excluded from dumps when None, like `files`). `ConversionResult.summary()` appends `f", {human sizes} ({saved:+}%), {report.describe()}"` → e.g. `jpg -> photo.webp (webp), 1.2 MB -> 410 KB (-66%), lossy, quality 78, SSIM 0.973`.
  - `ItemFinished.report: Report | None = None`, filled from the item's `ConversionResult`.
  - `Ssim` in `framework/options.py`; `CoreSettings.default_min_ssim: float = Field(0.97, ge=0.5, le=1.0)`.

- [ ] **Step 1: Write the failing tests:** `test_webp_report_saved_percent` (1000 → 340 gives `66.0`; 100 → 120 gives `-20.0`), `test_lossless_report_dumps_without_quality` (`"quality" not in report.model_dump(mode="json")`), `test_result_carries_converter_report` (a `make_converter` body returning a report → `convert(...).report == report`, and `summary()` ends with `"lossy, quality 78, SSIM 0.973"`), `test_result_without_report_dumps_no_key`, `test_batch_item_carries_report`, `test_default_min_ssim` (`0.97`, and `CONVERTLY_DEFAULT_MIN_SSIM=0.4` is rejected).
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement** the models; in `_execute` pass `out.report` to `ConversionResult`; in the batch, copy `result.report` into `ItemFinished`. Add the setting and its `.env.example` lines after `CONVERTLY_TOOL_MEMORY_LIMIT`:

```
# How close to the original a WebP must look (SSIM, 0.5-1.0) when --min-ssim is not given.
# CONVERTLY_DEFAULT_MIN_SSIM=0.97
```

- [ ] **Step 4: Run** `uv run pytest core/tests -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(be): let converters return a report` (`Refs #23`).

### Task 3: The WebP search

**Files:**
- Create: `core/convertly_core/optimize/webp.py`
- Modify: `core/convertly_core/errors.py`
- Test: `core/tests/optimize/test_webp_search.py`

**Interfaces:**
- Consumes: `ssim_frames` (Task 1).
- Produces:
  - `@dataclass(frozen=True) class Animation`: `frames: list[Image.Image]` (RGB or RGBA), `durations: list[int | None]`, `loop: int | None`, `extra: dict[str, Any]` (save kwargs such as `exif`, `icc_profile`).
  - `@dataclass(frozen=True) class Candidate`: `data: bytes`, `mode: Literal["lossy", "lossless"]`, `quality: int | None`, `ssim: float`.
  - `encode(anim: Animation, *, lossless: bool, quality: int, method: int) -> bytes`
  - `decode(data: bytes) -> list[Image.Image]` (all frames, RGBA or RGB)
  - `search_lossy(anim, *, min_ssim: float, on_step: Callable[[str], None] | None = None) -> Candidate`
  - `fit_size(anim, *, budget: int, on_step=None) -> Candidate`
  - `encode_lossless(anim, *, on_step=None) -> Candidate`
  - `optimize(anim, *, mode: Literal["auto", "lossy", "lossless"], min_ssim: float, target_size: int | None, on_step=None) -> Candidate`
  - `TargetSizeError(InvalidOptionsError)` in `core/convertly_core/errors.py` (code `invalid_options`: exit 2 in the CLI, the API's existing mapping for that code), message `"Cannot reach 50 KB: the smallest WebP at quality 1 is 83 KB"`.

- [ ] **Step 1: Write the failing tests** (small 64×64 images, seeded):
  - `test_lossy_passes_min_ssim`: `c = search_lossy(anim, min_ssim=0.97)`; `ssim_frames(anim.frames, decode(c.data)) >= 0.97`, `c.mode == "lossy"`.
  - `test_lossy_picks_lowest_passing_quality`: with `c.quality > 1`, encoding at `c.quality - 1` (method 4) scores below 0.97.
  - `test_lossy_encodes_about_seven_times`: count `on_step` calls during the search: `<= 8`.
  - `test_auto_keeps_smaller`: on a flat-colour image `optimize(mode="auto")` returns `"lossless"`; on seeded noise it returns `"lossy"`.
  - `test_fit_size_fits_budget`: `len(fit_size(anim, budget=b).data) <= b` for a reachable `b`, and it is the highest such quality (quality + 1 exceeds `b`).
  - `test_fit_size_unreachable_raises`: budget 10 bytes → `TargetSizeError` whose message contains the quality-1 size.
  - `test_auto_with_budget_prefers_lossless_that_fits` (spec builder call).
  - `test_final_encode_never_drops_below_min_ssim`: monkeypatch `encode` so `method=6` returns a worse image; `optimize` falls back to the method-4 bytes and still meets `min_ssim`.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** Lossy: binary search on `lo=1, hi=100` for the lowest quality whose decoded frames score ≥ `min_ssim` (assume monotonic; if quality 100 fails, return quality 100 with its score, the best lossy can do). `fit_size`: binary search for the highest quality with `len(data) <= budget`. `optimize`: run the requested branch(es) sequentially, keep the smaller (budget: lossless first if it fits), then re-encode the winner's quality with `method=6`; keep the method-6 bytes only if they are not larger and (lossy, no budget) still meet `min_ssim`, else keep the method-4 bytes. `on_step` receives `"quality 78"` / `"lossless"` / `"final"`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(be): search for the smallest webp that looks the same` (`Refs #23`).

### Task 4: `WebpConverter`

**Files:**
- Create: `core/convertly_core/converters/raster.py` (shared base), `core/convertly_core/converters/webp.py`
- Modify: `core/convertly_core/converters/image.py`, `core/convertly_core/converters/__init__.py`
- Test: `core/tests/converters/test_webp.py`; existing `core/tests/converters/test_image.py` must stay green

**Interfaces:**
- Consumes: `optimize`, `Animation`, `Candidate`, `TargetSizeError` (Task 3); `WebpReport`, `Ssim`, `default_min_ssim` (Task 2).
- Produces:
  - `RasterConverter(Converter, Resizable)` (abstract, not registered) in `raster.py`, holding `strip_metadata` and the decode / EXIF-orient / resize / mode-fitting helpers moved out of `ImageConverter`. `ImageConverter(RasterConverter)` keeps `quality` and its behaviour. *Plan decision:* the spec says `WebpConverter(ImageConverter)`, but that would inherit `quality` (jpg only) as a webp option in the catalog; a shared base gives the same reuse without it.
  - `WebpConverter(RasterConverter)`: `name = "webp"`, `sources = {"png","jpg","gif","bmp","tiff","webp"}`, `targets = {"webp"}`, `requires = (Module("PIL", extra="image", package="Pillow"), Module("numpy", extra="image"))`. Options: `mode: Literal["auto","lossy","lossless"] = "auto"`, `min_ssim: Ssim | MISSING = MISSING` (effective value `core_settings.default_min_ssim`), `target_size: ByteSize | MISSING = MISSING`. Docstrings on each field are the option descriptions.
  - Returns `ConverterOutput(files=[out], report=WebpReport(...))`, `original_size` = input file size, `new_size` = output size.

- [ ] **Step 1: Write the failing tests:**
  - `test_jpg_to_webp_meets_min_ssim_and_reports` (`report.ssim >= 0.97`, sizes match the files).
  - `test_animated_gif_stays_animated` (frames count, durations and loop equal the source's; Review Focus 1).
  - `test_transparency_kept` (output mode has alpha; a pixel with alpha 0 in the source has alpha 0 in the output; Review Focus 2).
  - `test_webp_to_webp_may_grow` (input already encoded at quality 1: result succeeds, `report.saved_percent` may be negative and equals the real sizes; Review Focus 3).
  - `test_lossless_with_target_size_rejected` and `test_min_ssim_with_target_size_rejected` (validation error naming both options).
  - `test_min_ssim_defaults_from_settings` (via `use_core_settings`, `default_min_ssim=0.99` → `report.ssim >= 0.99`).
  - `test_strip_metadata_and_resize_apply` (EXIF gone by default; `resize` bounds the output).
  - `test_progress_reported_per_encode` (several `encode` stages reach the callback).
  - `test_catalog_lists_webp_without_quality` (`converter_options("webp")` has `mode`, `min_ssim`, `target_size`, `resize`, `strip_metadata`, not `quality`).
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement** the base move (no behaviour change for `image`: run its tests first), then `WebpConverter`. WebP stores RGB/RGBA only: frames with alpha (RGBA, LA, PA, P with transparency) become RGBA, others RGB, high-depth via the existing 8-bit scaling. Keep animation for webp output. Map `TargetSizeError` so it surfaces as the converter's own expected error (not wrapped in `ConversionFailedError`).
- [ ] **Step 4: Run** `uv run pytest core/tests -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(be): add the webp optimizer converter` (`Closes #23` goes in the PR, here `Refs #23`).

### Task 5: Savings in `convertly convert`

**Files:**
- Modify: `cli/convertly_cli/common/output.py` (`result_line`), `cli/convertly_cli/convert/batch_output.py`, `docs/cli/convert.md`
- Test: `cli/tests/common/test_output.py`, `cli/tests/convert/test_convert.py`, `cli/tests/convert/test_batch_output.py`

**Interfaces:**
- Consumes: `ConversionResult.report`, `ItemFinished.report`, `WebpReport.describe()` (Task 2).

- [ ] **Step 1: Write the failing tests:** `test_result_line_appends_report` (line ends with `", lossy, quality 78, SSIM 0.973"`, sizes and percent as today), `test_convert_jpg_to_webp_prints_savings` (end to end with a real jpg: exit 0, stdout contains `SSIM`), `test_convert_webp_json_has_report` (`--json` object has `report.kind == "webp"` and `saved_percent`), `test_batch_line_shows_report`, `test_target_size_unreachable_exit_2` (Review Focus 4: exit 2, message names the smallest size).
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement**: append `f", {report.describe()}"` when `o.result.report` is set; the batch item line and JSON item get the same. In `docs/cli/convert.md` add a "WebP" section: what the search does, `--mode`, `--min-ssim`, `--target-size`, an example with its output line.
- [ ] **Step 4: Run** `uv run pytest cli/tests -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(be): show webp savings in convert` (`Refs #23`).

### Task 6: The report in Redis and the API

**Files:**
- Modify: `core/convertly_core/infra/records.py`, `core/convertly_core/infra/scripts.py`, the `succeed.lua` script (next to `scripts.py`), `worker/convertly_worker/tasks.py`, `api/convertly_api/conversions/schemas.py`, `docs/info/redis-keys.md`, then regenerate `docs/openapi.json` and `src/frontend/src/lib/api/schema.d.ts`
- Test: `core/tests/infra/` (records and scripts tests), `worker/tests/test_tasks.py`, `api/tests/conversions/` (or `api/tests/test_conversions.py`)

**Interfaces:**
- Consumes: `Report` (Task 2).
- Produces:
  - `ConversionRecord.report: Report | None = None`, JSON-decoded in the existing `_decode_json` validator (add `"report"`), serialised as JSON.
  - `succeed_args(conv, result, *, worker, now, report: Report | None) -> tuple[list[str], list[str]]`: `ARGV[6]` is the report JSON (`""` when none); the `TAKE_FILE` arguments move to `ARGV[7]…` (`unpack(ARGV, 12)` for the tail).
  - `ConversionOut.report: Report | None = Field(description="What the converter reports about the result, e.g. a WebP's savings and SSIM; null when it reports nothing.", examples=[None])`.

- [ ] **Step 1: Write the failing tests:** `test_succeed_stores_report` (run `SUCCEED` against the test Redis: `conv:{id}` has `report` JSON equal to the dumped report), `test_succeed_without_report_leaves_field_absent`, `test_record_decodes_report`, `test_worker_saves_report_of_webp_conversion` (worker test with a real jpg→webp job), `test_get_conversion_returns_report` (API), `test_reused_conversion_returns_report` (submitting the same file/target/options again returns the earlier record, report included).
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** In `succeed.lua`, after the `HSET`, `if ARGV[6] ~= '' then redis.call('HSET', KEYS[1], 'report', ARGV[6]) end`, and update every `ARGV[n]` index and the header comment. Pass `result.report` from `_succeed`. Add `report` (JSON, set by `SUCCEED` when the converter reported something) to the `conv:{id}` row of `docs/info/redis-keys.md`.
- [ ] **Step 4: Regenerate the contract:** from the repo root `make api-types`. Expected: `docs/openapi.json` and `schema.d.ts` gain `WebpReport` and `report`.
- [ ] **Step 5: Run** `uv run pytest core/tests worker/tests api/tests -q`, and `make test-fe` from the repo root. Expected: PASS.
- [ ] **Step 6: Commit** `feat(shared): expose the converter report in the api` (`Refs #23`).

### Task 7: `Program` requirement and versions

**Files:**
- Modify: `core/convertly_core/framework/requirements.py`, `core/convertly_core/framework/registry.py`, `core/convertly_core/framework/__init__.py`
- Test: `core/tests/framework/test_requirements.py`, `core/tests/framework/test_registry.py`

**Interfaces:**
- Produces:
  - `Requirement` gains `label` (abstract property: `"Pillow"`, `"ffmpeg"`), `kind` (`"module"` / `"program"`), `version(self) -> str | None` (default `None`) and `install_hint(self) -> str`.
  - `Module.version()`: `importlib.metadata.version(self.package or self.module)`, `None` when not installed. `Module.install_hint()`: `"pip install 'convertly-core[<extra>]'"`.
  - `@dataclass(frozen=True) class Program(Requirement)`: `program: str`, `version_args: tuple[str, ...] = ("--version",)`, `install: tuple[tuple[str, str], ...] = ()` (pairs `("windows"|"macos"|"linux", command)`; a tuple so it stays hashable for `check`'s cache). Found with `shutil.which`. `missing_reason()` → `"ffmpeg not found on PATH (install: winget install ffmpeg)"`, or without a command for this OS `"ffmpeg not found on PATH"`. `version()` runs `[path, *version_args]` with a 5 s timeout and returns the first output line, `None` on any error.
  - `current_os() -> Literal["windows", "macos", "linux"]` from `sys.platform`.
  - `registry.requirement_users() -> dict[Requirement, list[str]]`: every requirement of every registered converter → sorted converter names, in first-seen order.

- [ ] **Step 1: Write the failing tests:** `test_program_found_on_path` (monkeypatch `shutil.which`), `test_program_missing_reason_has_install_command_for_this_os` (monkeypatch `current_os` to each value), `test_program_version_first_line` (monkeypatch `subprocess.run`), `test_program_version_none_on_error`, `test_module_version_of_installed_package` (`Module("PIL", extra="image", package="Pillow").version()` is a non-empty string), `test_requirement_users_groups_converters` (with `isolated_registry`: two converters sharing a requirement → one key, both names).
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** Versions are never computed on the conversion path (`check` stays as it is).
- [ ] **Step 4: Run** `uv run pytest core/tests/framework -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(be): let converters require external programs` (`Refs #42`).

### Task 8: `convertly doctor`

**Files:**
- Create: `cli/convertly_cli/doctor/__init__.py`, `cli/convertly_cli/doctor/command.py`, `docs/cli/doctor.md`
- Modify: `cli/convertly_cli/app.py` (`cli.add_command`), `docs/cli/README.md`
- Test: `cli/tests/doctor/test_doctor.py`

**Interfaces:**
- Consumes: `requirement_users`, `check`, `Requirement.label/kind/version/install_hint` (Task 7).
- Produces: `doctor` Click command: `--strict`, `--json`, `--no-color`. JSON: `{"ok": bool, "requirements": [{"name", "kind", "found", "version", "converters", "install"}]}` (`install` only when missing).

- [ ] **Step 1: Write the failing tests:** `test_doctor_lists_pillow_with_version`, `test_doctor_names_missing_program_and_install_command` (register a fake converter needing `Program("ffmpeg", install=(("windows","winget install ffmpeg"),("macos","brew install ffmpeg"),("linux","sudo apt install ffmpeg")))` with `which` patched to `None`: output contains `ffmpeg` and this OS's command; the issue's acceptance criterion), `test_doctor_exit_0_when_missing`, `test_doctor_strict_exit_5_when_missing`, `test_doctor_strict_exit_0_when_complete`, `test_doctor_json_shape`.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement** in the style of `formats` (`choose_mode`, `Printer`). Rich/plain: one line per requirement, `✓ Pillow 13.0.0  image, webp` / `✗ ffmpeg  missing: …` then `install: <command>`; a last line `All requirements found.` or `N missing (pass --strict to fail on it).`. Write `docs/cli/doctor.md` and add the row to `docs/cli/README.md`.
- [ ] **Step 4: Run** `uv run pytest cli/tests/doctor -v`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(be): add convertly doctor` (`Refs #42`).

### Task 9: `describe_file` and `convertly info`

**Files:**
- Modify: `core/convertly_core/framework/converter.py`, `core/convertly_core/converters/raster.py`
- Create: `cli/convertly_cli/info/__init__.py`, `cli/convertly_cli/info/command.py`, `docs/cli/info.md`
- Modify: `cli/convertly_cli/app.py`, `docs/cli/README.md`
- Test: `core/tests/converters/test_describe.py`, `cli/tests/info/test_info.py`

**Interfaces:**
- Produces:
  - `Converter.describe_file(cls, path: Path) -> dict[str, str]` classmethod, default `{}`; never raises for an unreadable file of its own family (returns `{}`).
  - `RasterConverter.describe_file`: keys in this order, present only when they apply: `"Dimensions"` (`"4032 × 3024"`), `"Colour mode"` (`"RGB"`), `"Bit depth"` (`"8"`), `"Frames"` (only when > 1), `"EXIF"` (`"yes"`/`"no"`), `"Orientation"` (when EXIF 274 ≠ 1: e.g. `"rotated 90° (EXIF 6)"`), `"GPS"` (`"present"`/`"none"`, when EXIF exists), `"Colour profile"` (ICC description or `"none"`).
  - `info` command: `FILE...`, `--json`, `--no-color`. Details: merged from every *available* converter whose `sources` include the detected format, first value per key wins. JSON per file: `{"file", "format", "label", "category", "size", "extension_format", "extension_matches", "details": {...}, "can_become": [...]}`; several files → a JSON list.

- [ ] **Step 1: Write the failing tests:** `test_describe_phone_photo` (`make_image("p.jpg", exif={274: 6, 34853: {1: "N"}})` → `Orientation` mentions `6`, `GPS == "present"`; the issue's acceptance criterion), `test_describe_animated_gif_frames`, `test_describe_unreadable_returns_empty`, `test_info_shows_format_size_and_can_become` (targets from the catalog), `test_info_warns_when_extension_lies` (JPEG bytes in `photo.png`; Review Focus 5), `test_info_empty_file_exit_3` (and an unreadable/missing one; Review Focus 5), `test_info_several_files_json_list`.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** The extension's format: the registered format whose `extensions` contain the lower-cased suffix (none → no warning). A file that fails detection is reported as an error entry and the command exits 3 after printing the others. Write `docs/cli/info.md`, add the README row.
- [ ] **Step 4: Run** `uv run pytest core/tests/converters cli/tests/info -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(be): add convertly info` (`Refs #42`).

### Task 10: `convertly compare`

**Files:**
- Create: `cli/convertly_cli/compare/__init__.py`, `cli/convertly_cli/compare/command.py`, `docs/cli/compare.md`
- Modify: `core/convertly_core/optimize/ssim.py`, `cli/convertly_cli/app.py`, `docs/cli/README.md`
- Test: `core/tests/optimize/test_ssim.py`, `cli/tests/compare/test_compare.py`

**Interfaces:**
- Consumes: `ssim_frames` (Task 1).
- Produces:
  - `compare_files(a: Path, b: Path) -> Similarity` in `ssim.py`, `@dataclass(frozen=True) Similarity(score: float, resized: bool)`: decodes both with Pillow (EXIF-oriented, all frames), resizes `b`'s frames to `a`'s size (LANCZOS) when they differ; frame counts that differ compare the first frame only.
  - `compare` command: `A B`, `--json`, `--no-color`. JSON: `{"a": {"file","format","size"}, "b": {...}, "difference_bytes", "difference_percent", "ssim": float | null, "resized": bool, "note": str | null}`.

- [ ] **Step 1: Write the failing tests:** `test_compare_files_same_image_is_one`, `test_compare_files_resizes_second`, `test_compare_png_and_its_webp` (CLI: sizes, percent, SSIM ≥ 0.97 after a webp conversion), `test_compare_reports_resize`, `test_compare_non_images_sizes_only` (two text files: `ssim` null, `note` says why), `test_compare_missing_file_exit_3`.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** SSIM is computed only when both files are in the `image` category and `PIL` + `numpy` are available; otherwise `note` = `"No similarity score: only images are compared"` or the missing requirement's reason. Write `docs/cli/compare.md`, add the README row.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(be): add convertly compare` (`Refs #42`).

### Task 11: `convertly docs`

**Files:**
- Create: `cli/convertly_cli/docs/__init__.py`, `cli/convertly_cli/docs/command.py`, `cli/convertly_cli/docs/render.py`, `docs/cli/docs.md`
- Modify: `cli/convertly_cli/app.py`, `docs/cli/README.md`
- Test: `cli/tests/docs/test_docs.py`

**Interfaces:**
- Consumes: `catalog()` and `Catalog` (`framework/catalog.py`, `catalog_schemas.py`).
- Produces: `markdown(cat: Catalog) -> str` in `render.py`; `docs` command with `-o/--output FILE` (stdout by default; refuses to overwrite without `--force`, exit 3, like `convert`).

- [ ] **Step 1: Write the failing tests:** `test_docs_lists_every_registered_conversion` (every `(s, t)` from `registry.supported() + registry.unavailable()` appears in the conversions section; the issue's acceptance criterion), `test_docs_lists_every_option` (each converter's options with type, default, range, choices and targets), `test_docs_marks_unavailable_with_reason`, `test_docs_writes_file`, `test_docs_refuses_overwrite`, `test_docs_output_is_stable` (two runs give identical text: no dates, no machine paths).
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** Sections: `# Convertly formats`, `## Formats` (table: label, category, extensions, aliases, MIME), `## Conversions` (per source: targets, converter, and "needs …" when unavailable), `## Converters` (per converter: an options table). Write `docs/cli/docs.md`, add the README row.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(be): add convertly docs` (`Refs #42`).

### Task 12: `convertly benchmark` and the README number

**Files:**
- Create: `core/convertly_core/optimize/benchmark.py`, `cli/convertly_cli/benchmark/__init__.py`, `cli/convertly_cli/benchmark/command.py`, `docs/cli/benchmark.md`
- Modify: `cli/convertly_cli/app.py`, `docs/cli/README.md`, `README.md` (repo root), `docs/superpowers/specs/2026-12-14-cli-inspect-and-webp-optimizer-design.md` (Status `Done`), this plan (Status `Done`)
- Test: `core/tests/optimize/test_benchmark.py`, `cli/tests/benchmark/test_benchmark.py`

**Interfaces:**
- Consumes: `optimize`, `search_lossy`, `encode`, `decode`, `Animation` (Task 3), `ssim_frames` (Task 1).
- Produces:
  - `sample_images() -> list[tuple[str, Image.Image]]`: deterministic (seed 0), 512×512: `gradient`, `noise`, `text` (ImageDraw lines and blocks), `flat` (flat colours with shapes), `photo-like` (blurred noise over a gradient), `transparent` (RGBA shapes).
  - `@dataclass(frozen=True) ImageScore(name, original_size: int, ours_size, ours_mode, ours_quality: int | None, ours_ssim, baseline_size, baseline_ssim)`; `@dataclass(frozen=True) BenchmarkResult(min_ssim, baseline_quality: int, images: list[ImageScore], ours_total: int, baseline_total: int)` with property `saved_percent` over the totals.
  - `run_benchmark(images: Sequence[tuple[str, Image.Image]], *, min_ssim: float, on_image: Callable[[str], None] | None = None) -> BenchmarkResult`.
  - `benchmark` command: `[PATHS]...` (files, and folders' direct image children), `--min-ssim` (default from settings), `--json`, `--no-color`.

- [ ] **Step 1: Write the failing tests:**
  - `test_samples_are_deterministic` (two calls give byte-identical images).
  - `test_baseline_quality_passes_every_image` (each `baseline_ssim >= min_ssim`, and at `baseline_quality - 1` at least one image fails).
  - `test_ours_meets_min_ssim_everywhere`.
  - `test_headline_over_total_bytes` (`saved_percent == round((1 - ours_total / baseline_total) * 100, 1)`).
  - CLI: `test_benchmark_default_set_prints_headline` (stdout has `% smaller than a fixed quality` and `SSIM ≥ 0.97`), `test_benchmark_json_shape`, `test_benchmark_skips_non_images_with_note`, `test_benchmark_min_ssim_flag`.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement `run_benchmark`.** Ours: `optimize(mode="auto")` per image. Baseline: start at the maximum of the per-image lossy qualities from `search_lossy` (method 4); encode every image at that quality with Pillow's defaults (`method=4`); while any image scores below `min_ssim`, raise the quality by 1 (cap 100). Headline text: `"{saved}% smaller than a fixed quality ({q}) at the same guaranteed SSIM ≥ {min_ssim}"`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Record the number.** Run `uv run convertly benchmark`, write `docs/cli/benchmark.md` (what it measures, why this baseline, the full table from that run), add the README row in `docs/cli/README.md`, and add one line to the root `README.md`: the headline with a link to `docs/cli/benchmark.md`.
- [ ] **Step 6: Mark done.** Set Status to `Done` in the spec and this plan.
- [ ] **Step 7: Full check.** From the repo root `make check`. Expected: all green.
- [ ] **Step 8: Commit** `feat(be): add convertly benchmark` (`Refs #42`).

### Task 13: `doctor` reports the installation, and a missing CLI dependency fails cleanly

Added during the build at the owner's request: `convertly --help` crashed with a traceback when the installed environment lacked a new dependency, and `doctor` could not help because it could not start either.

**Files:**
- Modify: `cli/convertly_cli/main.py`, `cli/convertly_cli/doctor/command.py`, `docs/cli/doctor.md`, `docs/superpowers/specs/2026-12-14-cli-inspect-and-webp-optimizer-design.md` (doctor section: one paragraph on the additions)
- Create: `cli/convertly_cli/doctor/installation.py` (gathering the facts; `command.py` keeps rendering)
- Test: `cli/tests/test_main.py` (or the existing entry-point test file), `cli/tests/doctor/test_installation.py`, `cli/tests/doctor/test_doctor.py`

**Interfaces:**
- Consumes: `convertly_core.__version__`; `importlib.metadata` (`distribution`, `requires`, `version`, `direct_url.json`); `completion/install.py` (`script_path(shell)`, `hook_files(shell)`, `MARKER`), `completion/cache.py` (`cache_path()`); everything `doctor` already uses.
- Produces (in `installation.py`, all plain dataclasses, no rendering):
  - `Install(version: str, python: str, executable: str, environment: str, editable_source: str | None)`: `editable_source` is the checkout path from `convertly-cli`'s `direct_url.json` when `dir_info.editable` is true, else None.
  - `Package(name: str, wanted: str, installed: str | None, required_by: str, optional_extra: str | None)` with property `problem -> Literal["missing", "mismatch"] | None` (`mismatch` only for `==` pins whose installed version differs; an optional package that is missing is `missing` but rendered as optional and never counted by `--strict`).
  - `Completion(shell: str, script: str, script_exists: bool, hook_file: str | None)` (hook_file: the first of `hook_files(shell)` that contains `MARKER`), plus `cache: str` and `cache_exists: bool` once for all shells.
  - `install() -> Install`, `packages() -> list[Package]` (every requirement of `convertly-cli` and `convertly-core`, including those behind `extra == '<x>'` markers, which set `optional_extra`; `convertly-core` itself is skipped as a requirement of the CLI since it is reported as the install), `completions() -> tuple[list[Completion], str, bool]`.
- `doctor` output, in this order: Convertly (version, Python, environment, "editable from <path>" or "installed package"), Python packages (one line each; ok / missing / version mismatch "installed X, wants Y"; optional ones marked "optional, convertly-core[image]"), Tab completion (per shell: installed with script and profile file, or "not installed (convertly completion install)"; then the cache file and whether it exists), then the existing converter requirements. JSON gains `"convertly": {...}`, `"packages": [...]`, `"completion": {"shells": [...], "cache": ..., "cache_exists": ...}`; `"ok"` also turns false for a missing required package or a mismatch. `--strict` exits 5 for those too.
- `main.py`: `from convertly_cli import app` is wrapped; a `ModuleNotFoundError` prints to stderr `convertly cannot start: the Python package '<name>' is missing. Reinstall it: make install-cli (from the repository), or uv sync in src/backend.` and exits 5. Only `ModuleNotFoundError` whose `name` is not a `convertly_` module is caught; anything else still raises.

- [ ] **Step 1: Write the failing tests:** `test_main_reports_missing_dependency` (set `sys.modules["questionary"] = None` with monkeypatch, drop `convertly_cli.app` and its submodules from `sys.modules`, call `main(["--help"])`: exit 5, stderr names `questionary`, no traceback), `test_install_detects_editable` (monkeypatch the distribution's `direct_url.json`), `test_packages_flags_missing_and_mismatch` (monkeypatch `importlib.metadata.version` to raise `PackageNotFoundError` for one and return another version for one), `test_optional_extra_missing_is_not_a_problem_for_strict`, `test_completions_reports_installed_shell` (tmp home with a script and a profile containing `MARKER`) and `..._not_installed`, `test_doctor_shows_sections_in_order`, `test_doctor_json_has_install_packages_completion`, `test_doctor_strict_exit_5_on_mismatch`.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** Parse requirement strings without new dependencies: names, an optional `==`/other specifier, and an optional `extra == '<x>'` marker are all the metadata uses (see `importlib.metadata.requires("convertly-core")`); compare only `==` pins, show other specifiers as wanted without judging them. Update `docs/cli/doctor.md` (new sections, sample output, the startup message) and the spec's doctor paragraph.
- [ ] **Step 4: Run** `uv run pytest cli/tests -q`, ruff, ty, and `make docs-check` from the repo root. Expected: PASS.
- [ ] **Step 5: Commit** `feat(be): show the installation in convertly doctor` (`Refs #42`).
