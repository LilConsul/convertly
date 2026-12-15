# CLI inspect and diagnose, and the WebP optimizer

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-14 | 2026-12-14 | [Denys Shevchenko](https://github.com/LilConsul) |

Issues: https://github.com/LilConsul/convertly/issues/42 (CLI:4, epic #38) and
https://github.com/LilConsul/convertly/issues/23 (WebP optimizer). One PR closes both.

## Why

Epic #38 wants a new user to understand a file, the installation and a result from the CLI
alone. #42 adds the commands for that. Two of them depend on #23: `compare` scores similarity
with the WebP optimizer's SSIM, and the "headline number for the README" that `benchmark` must
produce is #23's own benchmark (our WebP against Pillow's default). Building them together
means `compare` and `benchmark` get real numbers instead of placeholders.

Today `convertly photo.jpg -t webp` fails with "No conversion from jpg to webp": WebP output is
reserved for the optimizer, and no converter reports anything beyond the output file.

## Goals

- `WebpConverter`: the smallest WebP that still looks like the original (SSIM at least
  `min_ssim`), with the savings reported.
- A converter report (`WebpReport`) that travels converter → engine → CLI, and worker → Redis
  record → API (`GET /api/v1/conversions/{id}`).
- New commands: `convertly info`, `compare`, `doctor`, `docs`, `benchmark`.
- A `Program` requirement, so converters can need external tools and `doctor` can check them.
- Nothing per format in the CLI: every command reads the registry, the formats and the reports.

## Non-goals

- `convertly config`. It is dropped from #42: the five engine settings rarely change, and a
  real user config (default options, presets from #41) is its own feature and issue.
- Showing the report in the web UI. The API exposes it and the generated frontend types
  include it; a frontend issue renders it.
- PDF and media details in `info` (#26, #33, #34): they come with those converters through the
  same hook.
- `PdfToImageConverter`. The search is written as plain functions it can reuse later.

## Anti-goals

- An output that fails `min_ssim` (unless the user asked for `target_size`, see below). The
  optimizer must never trade the visual promise for size silently.
- A result that hides how it compares: the report always gives the real sizes, a negative saving
  included, and `benchmark` publishes the honest comparison with Pillow.
- Heavy dependencies for one function: no scikit-image or scipy.
- Hard-coded format, converter or tool lists in the CLI.

## Constraints

- Python 3.14, uv workspace; core stays free of web dependencies.
- New engine settings go into `convertly_core.core_settings` **and** `.env.example`
  (`default_min_ssim = 0.97`).
- `docs/openapi.json` and `src/frontend/src/lib/api/schema.d.ts` are regenerated, never edited
  (`make api-types`). This makes the PR `[Shared]`; CODEOWNERS pulls in the frontend reviewers
  for the contract.
- The worker image is sandboxed (read-only root, memory and pid limits): the search keeps one
  decoded reference (all its frames, as `ImageConverter` already does, under the existing
  `max_image_pixels` cap) and one candidate at a time. No new limit for animations.
  *(Builder call.)*
- Every new CLI command supports the existing output modes (rich, plain, `--json`) and exit
  codes, and gets a page in `docs/cli/` with the standard header.

## Approaches

The PR's shape was decided in conversation: all of #42 (minus `config`) and #23 in one PR, with
the report exposed by the API too.

For SSIM, two implementations were considered:

| | Own NumPy SSIM (chosen) | scikit-image `structural_similarity` |
|:--|:--|:--|
| Dependency | `numpy` only (~20 MB) | scikit-image + scipy (~100+ MB in the worker image) |
| Correctness | ours to prove with tests against known values | battle-tested |
| Fit | #23 already allows "a small NumPy version" | one function for a large dependency tree |

Chosen: our own NumPy SSIM, because it keeps the worker image small and #23 explicitly allows
it; correctness is pinned by tests (identical images = 1.0, known values for noise and blur,
symmetry).

For `benchmark`, "conversion speed per file" was considered first and dropped: #23 defines the
headline number as size savings against Pillow at the same quality. Two baselines were then
considered: Pillow's default (quality 80), whose SSIM often falls below 0.97 so the number mixes
size and quality, and the lowest single quality that lets every image pass `min_ssim`. The
second was chosen: it is what you would do without the search, at the same guarantee.

## Design

### Core: SSIM (`convertly_core/optimize/ssim.py`)

- `ssim(a, b) -> float` on two Pillow images of the same size. Standard SSIM (Wang et al.
  2004): 11×11 Gaussian window, σ = 1.5, K1 = 0.01, K2 = 0.03, on luminance (`L`, 8-bit). The
  Gaussian filter is separable and done with NumPy only.
- Alpha: both images are composited onto the same background before scoring, so a change in
  transparent pixels that is invisible does not count, and a visible one does.
- Animated images: the score is the minimum over frames (the weakest frame decides).
- `numpy` joins the `image` extra of `convertly-core`.

### Core: the WebP search (`convertly_core/optimize/webp.py`)

Plain functions, no converter state, so `PdfToImageConverter` can reuse them:

- **Lossy:** binary search over quality 1–100 (about 7 encodes): encode, decode, score against
  the original, keep the lowest quality that passes `min_ssim`.
- **Lossless:** one encode.
- **`auto`:** both, keep the smaller file. `lossy` / `lossless` run only one.
- **`target_size`:** the highest quality whose file fits the budget (SSIM is reported, not
  required). If quality 1 does not fit, raise a clear `ConvertlyError` naming the smallest
  size reached. In `auto`, the lossless encode wins if it fits the budget (it is the better
  image), otherwise the lossy search runs. *(Builder call.)*
- **A result larger than the input** (webp→webp, a tiny PNG): kept as is, and the report shows
  a negative saving. No fallback to the input bytes and no Pillow baseline in the report: that
  comparison is `benchmark`'s job. *(Builder call.)*
- Search encodes use a fast method; the final encode uses `method=6`.
- Animated input stays animated (frames, per-frame timing, loop); transparency is kept.

### Core: `WebpConverter` (`converters/webp.py`)

- `WebpConverter(ImageConverter)`, `name = "webp"`, sources png, jpg, gif, bmp, tiff, webp;
  `targets = {"webp"}`. It reuses `ImageConverter`'s decode, EXIF orientation, mode fitting,
  `resize` and `strip_metadata`.
- Options: `mode: Literal["auto", "lossy", "lossless"] = "auto"`, `min_ssim: Ssim` (defaults to
  `core_settings.default_min_ssim`), `target_size: ByteSize | None`.
  `Ssim = Annotated[float, Field(ge=0.5, le=1.0)]` goes into `framework/options.py`.
- A `model_validator` rejects `mode="lossless"` with `target_size`, and `min_ssim` given
  explicitly together with `target_size` (the budget replaces the quality bar; ignoring
  `min_ssim` silently would break the anti-goal). *(Builder call.)*
- Reports progress per encode, so the CLI bar and the API percent move during the search.

### Core: reports

- `WebpReport` (in `framework/models.py`): `kind: Literal["webp"]`, `original_size`,
  `new_size`, `mode`, `quality` (absent for lossless), `ssim`, computed `saved_percent`.
- `Report = Annotated[WebpReport, Field(discriminator="kind")]`, written as a union so later
  reports (PDF fidelity) join it.
- `ConverterOutput.report: Report | None = None`; the engine copies it to
  `ConversionResult.report`. `ConversionResult.summary()` appends the savings line when there
  is a report, e.g. `jpg -> photo.webp (webp), 1.2 MB -> 410 KB (-66%), quality 78, SSIM 0.973`.
- A batch passes each file's report through to its per-file result line and the JSON output.

### Worker, Redis, API

- The worker stores the report on success in `conv:{id}` as a JSON field `report`
  (`ConversionRecord.report: Report | None`, decoded like `options`). `docs/info/redis-keys.md`
  documents the field.
- `ConversionOut.report: Report | None` with a description and example. A reused conversion
  returns the earlier record, so its report comes with it; nothing to copy.
- `make api-types` regenerates `docs/openapi.json` and `schema.d.ts`.

### Core: `Program` requirement (`framework/requirements.py`)

- `Program(name, version_args=("--version",), install={"windows": ..., "macos": ...,
  "linux": ...})`: found with `shutil.which`; `missing_reason` says what is missing and the
  install command for the current OS.
- A `version()` method (also on `Module`, via `importlib.metadata`) for `doctor`. Version
  lookups run only in `doctor`, never on the conversion path.
- No converter uses it yet; tests register a fake converter that needs a missing program.

### Core: `describe_file` hook

- A classmethod on `Converter`, `describe_file(path) -> dict[str, str]`, default empty. Each
  converter family fills in what it knows. `ImageConverter` reports dimensions, colour mode,
  bit depth, animation frames, EXIF present, EXIF orientation, GPS present, colour profile.
- `info` asks every available converter whose `sources` include the file's format and merges
  the details, so a new family adds to `info` with no CLI change.

### CLI commands (`src/backend/cli/convertly_cli/`)

All support rich, plain and `--json`, and the existing exit codes.

- **`convertly info FILE...`:** detected format (and a warning when the extension disagrees),
  size, the `describe_file` details, and "can become: …" from the catalog.
- **`convertly compare A B`:** both sizes, the difference (bytes and percent), formats, and the
  SSIM score when both are images (decoded and, if sizes differ, the second resized to the
  first, which the output says). Other formats: sizes only, with a line saying why there is no
  score.
- **`convertly doctor`:** every requirement the registry knows (Python modules and programs),
  found or not, with versions, which conversions each one enables, and the exact install
  command for the current OS for each missing one. It is a report: exit 0 even when something
  is missing (a partial install, core without an extra, is normal). `--strict` exits 5
  ("a required tool is missing") when anything is missing, for scripts and CI.
  *(Builder call.)* Added during the build, at the owner's request: `doctor` also reports the
  installation (version, Python, environment, the checkout of an editable install), every
  Python package of `convertly-cli` and `convertly-core` (missing, or off its `==` pin; an
  optional one such as `numpy` is marked and never fails `--strict`) and where Tab completion
  is installed. So that `doctor` stays reachable, `convertly` prints one line and exits 5 when
  a CLI library is missing, instead of a traceback.
- **`convertly docs [-o FILE]`:** a Markdown page of every format (label, extensions,
  category), every conversion and every converter's options (type, default, range, choices,
  which targets they apply to), generated from the catalog and the schemas. Stdout by default.
- **`convertly benchmark [PATHS...]`:** compares our per-image search with the best a single
  fixed quality can do. The baseline is the lowest one Pillow WebP quality at which *every*
  image in the set reaches `min_ssim` (what you would have to pick without the search). For
  each image: our size, quality and SSIM, and the baseline's size and SSIM. Headline, over
  total bytes (not a per-file average): "X% smaller than a fixed quality at the same
  guaranteed SSIM ≥ 0.97". `--min-ssim` changes the bar for both. Without paths it uses a
  built-in sample set (see below). *(Decided in review: option 1.)*
- Tab completion and the completion cache pick the commands up through the Click app; bump the
  cache schema if the catalog shape changes.

### Documentation

- `docs/cli/`: a page each for `info`, `compare`, `doctor`, `docs`, `benchmark`, plus a WebP
  section in `convert.md`; the command table in `docs/cli/README.md`.
- The benchmark result goes into the root `README.md` as one line linking to the
  `benchmark` page (the README stays short).
- `.env.example`: `CONVERTLY_DEFAULT_MIN_SSIM`.

## Left to the builder

- The built-in benchmark sample set: generated images (gradients, noise, text, flat colour,
  transparency) or small committed sample photos with a clear licence. Prefer generated if
  the numbers stay representative.
- Exact rich/plain layouts of the new commands, following `formats` and `convert`.
- Whether the lossy and lossless branches of `auto` run in parallel (memory limits in the
  worker sandbox argue for sequential).
- Commit order inside the PR. Suggested: SSIM → search → converter + report → worker/API →
  `Program` + `doctor` → `describe_file` + `info` → `compare` → `docs` → `benchmark` → docs.
