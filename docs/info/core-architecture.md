# Core architecture: `convertly_core`

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-11-30 | 2026-12-20 | [Denys Shevchenko](https://github.com/LilConsul) |

What the conversion engine looks like today and how its parts depend on each other.
To add formats, converters or options, see [How to extend the core](../howto/extend-core.md).

The core holds only the logic that the **CLI and the API both reuse**: format detection, the
converter framework, option validation, and one entry point, `convert()`, plus `run_job()`,
which runs a queued `Job` through it for the worker. Its only hard
dependencies are `pydantic` and `pydantic-settings`. Conversion libraries (Pillow, ...) come
from optional extras and are imported inside `_convert`, never at import time.

## Dependency diagram

Read it top to bottom: an arrow `A → B` means "A imports B", and every arrow points down,
so there are no cycles. (The registry also imports `converters/` lazily, the first time
it is asked for a converter, so nothing depends on import order.)
An arrow into the "Building blocks" box means the module uses those blocks. `errors` and
`core_settings` are used by nearly every module, so their arrows are left out.

```mermaid
%%{init: {"flowchart": {"curve": "linear", "nodeSpacing": 50, "rankSpacing": 60}}}%%
flowchart TB
    cli["<b>convertly_cli</b><br/><small>convertly command</small>"]
    api["<b>convertly_api</b><br/><small>FastAPI</small>"]
    worker["<b>convertly_worker</b><br/><small>taskiq</small>"]

    jobs["<b>jobs</b><br/><small>Job · run_job()</small>"]

    engine["<b>engine</b><br/><small>convert()</small>"]
    converters["<b>converters/</b><br/><small>ImageConverter</small>"]
    framework["<b>framework/</b><br/><small>Converter · registry · requirements · run_tool</small>"]

    subgraph L4["Building blocks"]
        options["<b>framework/options</b><br/><small>Quality · Dimensions · Resizable</small>"]
        models["<b>framework/models</b><br/><small>ConverterOutput · ConversionResult</small>"]
        formats["<b>formats/</b><br/><small>Format · detect_format()</small>"]
        progress["<b>progress</b><br/><small>Progress · ProgressCallback</small>"]
    end

    subgraph L5["Foundation · used by nearly every module"]
        errors["<b>errors</b><br/><small>ConvertlyError + codes</small>"]
        settings["<b>core_settings</b><br/><small>CoreSettings</small>"]
    end

    cli --> engine
    worker --> jobs
    api --> jobs
    jobs --> engine
    cli --> framework
    api --> framework
    engine --> framework
    converters -- "registers with" --> framework

    engine --> L4
    converters --> L4
    framework --> L4
    options --> formats

    %% invisible links: layout only
    api ~~~ converters
    formats ~~~ errors
    models ~~~ settings

    classDef consumer fill:#e8eefc,stroke:#4a6fd1,stroke-width:1.5px,color:#14213d
    classDef entry fill:#fde8d7,stroke:#e07b39,stroke-width:2px,color:#3d2414
    classDef plugin fill:#e3f4e8,stroke:#3f9a5c,stroke-width:1.5px,color:#123d20
    classDef core fill:#efe7fb,stroke:#7c5cc4,stroke-width:2px,color:#26173d
    classDef block fill:#f4f4f5,stroke:#71717a,stroke-width:1.5px,color:#18181b
    classDef base fill:#fafafa,stroke:#a1a1aa,stroke-width:1px,stroke-dasharray:4 3,color:#3f3f46

    class cli,api,worker consumer
    class engine,jobs entry
    class converters plugin
    class framework core
    class options,formats,models,progress block
    class errors,settings base

    style L4 fill:transparent,stroke:#a1a1aa
    style L5 fill:transparent,stroke:#d4d4d8,stroke-dasharray:4 3
```

`errors`, `core_settings` and `models` import nothing from the core; `formats` only imports
`errors`. The public API (`convertly_core/__init__`) re-exports `convert`, `Job`,
`run_job`, `JOB_SCHEMA_VERSION`, `Progress`, `ProgressCallback`, the errors, `Converter`,
`register`, `run_tool`, the two result models and `Resizable`. `jobs` sits on top of `engine`
(it only imports `convert`); `progress` imports nothing from the core.

What the consumers use:

| Consumer | Uses |
|---|---|
| CLI | `engine.convert` (with `options_are_strings=True`), `registry.supported/unavailable/describe`, `errors` (exit codes), `options.kebab` |
| API | `registry.supported`, `Job` (built and queued; more to come: `describe`, error codes → HTTP status) |
| Worker | `run_job` (with `cancelled=`, `secrets=` and `progress=`, a throttled `ProgressReporter` that writes to Redis), `Progress` |

## The two registries

```mermaid
flowchart LR
    subgraph fmt["formats/base.py"]
        F1["class Png(Format): ..."] -- "registers itself<br/>on definition" --> FORMATS[("FORMATS<br/>name / alias → format")]
    end
    subgraph reg["framework/registry.py"]
        C1["@register<br/>class ImageConverter(Converter)"] --> PAIRS[("by name<br/>by (source, target) pair")]
    end
    FORMATS -. "register() rejects<br/>unknown formats" .- C1
```

- **Formats** register when their class is defined. Each has extensions, a MIME type,
  aliases, and either `magic` prefixes or a custom `sniff()`. Text formats are picked by
  extension and confirmed with `check_text()`.
- **Converters** register with `@register`, which refuses abstract classes, missing
  `name`/`sources`/`targets`, unknown format names, duplicate names, and pairs another
  converter already owns. So every `(source, target)` pair maps to exactly one converter.
- A converter whose `requires` are missing (e.g. Pillow not installed) stays registered but
  appears in `registry.unavailable()` with the reason, not in `registry.supported()`.
  `registry.available_names()` lists the names of the converters that can run in this process
  (a worker publishes them in its heartbeat); `registry.conversions_for(names)` turns names back
  into `(source, target, converter)` rows without checking requirements (the API, which learns
  from the workers what can run).

## What happens in `convert()`

```mermaid
sequenceDiagram
    autonumber
    participant Caller as CLI / API
    participant Engine as engine.convert
    participant Formats as formats
    participant Registry as registry
    participant Conv as Converter

    Caller->>Engine: convert(src, "jpg", {"quality": 80})
    Engine->>Engine: src exists? target is a known format?
    Engine->>Formats: size limit, then detect_format(src)
    Formats-->>Engine: "png"
    Engine->>Registry: find("png", "jpg")
    Registry-->>Engine: ImageConverter
    Engine->>Conv: validate options (context: source, target)
    Engine->>Conv: run(src, "png", "jpg", work_dir)
    Conv->>Conv: requirements met? → else MissingToolError
    Conv->>Conv: _convert() → ConverterOutput(files)
    Conv->>Conv: crash → ConversionFailedError · empty output → ConversionFailedError
    Conv-->>Engine: files
    Engine->>Engine: one file as-is · several → zip
    Engine->>Engine: atomic move into out_dir (OutputExistsError unless overwrite)
    Engine->>Engine: delete work_dir
    Engine-->>Caller: ConversionResult
```

Every failure that leaves `convert()` is a `ConvertlyError` subclass with a stable `code`;
Pydantic `ValidationError`s never escape, and option values are never echoed in errors.

| Code | Error | CLI exit |
|---|---|---|
| `unsupported` | `UnsupportedConversionError` | 2 |
| `invalid_options` | `InvalidOptionsError` (carries per-field `errors`) | 2 |
| `invalid_input` | `InvalidInputError` | 3 |
| `input_too_large` | `InputTooLargeError` | 3 |
| `output_exists` | `OutputExistsError` | 3 |
| `missing_tool` | `MissingToolError` | 5 |
| `conversion_failed` | `ConversionFailedError` | 6 |
| `timeout` | `ToolTimeoutError` (an external program ran past `tool_timeout_seconds` or its CPU budget); the worker also records it when a conversion passes its whole-conversion deadline (`CONVERSION_TIMEOUT_SECONDS`), and the scheduler when one waits in the queue past `QUEUE_TIMEOUT_SECONDS` | 6 |

## Jobs, progress and external programs

**`Job`** (`engine/jobs.py`) is a conversion as a queue message: a frozen Pydantic model with
`schema_version` (`Literal[1, 2]`, `JOB_SCHEMA_VERSION` is 2; other versions fail validation),
`conversion_id`, `source` (path in shared storage), `source_format` (the format the API
detected on upload; a stored blob has no extension, so text formats, which are recognised by
extension, could not be detected from it; `None` in version 1 messages, which detect it),
`target`, `options` (JSON values,
validated by the converter only when the job runs), `out_dir` and an optional `request_id`
for tracing. Unknown fields are rejected. Secrets such as passwords are **never** part of a
`Job` (it is stored in the queue stream). After acquiring the lease, the worker decrypts
`sealed_secrets` from the conversion record and passes them to `run_job`. The shared PDF
converter uses the password to open the input for reading. [Redis keys](redis-keys.md)

```python
def run_job(
    job: Job,
    *,
    secrets: Mapping[str, str] | None = None,
    progress: ProgressCallback | None = None,
    cancelled: CancelCheck | None = None,
) -> ConversionResult
```

`run_job` calls `convert()` with `options | secrets` (secrets win), `out_dir=job.out_dir`
and `overwrite=True`, since the output directory belongs to the job and a retried job must
be able to replace a half-finished earlier attempt.

**Progress** (`framework/progress.py`): `Progress(fraction, stage)` is a frozen dataclass
(`fraction` must be within 0..1) and `ProgressCallback = Callable[[Progress], None]`.
`convert(..., progress=)` and `run_job(..., progress=)` take one. The engine reports
`Progress(0.0, "start")` just before the converter runs and `Progress(1.0, "done")` once the
output is in place (not on failure). In between, converters call
`self.report_progress(fraction, stage)`, a no-op unless a callback is installed for the
current `run()`; `ImageConverter` reports `decode` (0.1) and `encode` (0.5). The callback is
called synchronously and every time: throttling is the worker's job, not the core's.

**External programs** (`framework/process.py`): converters call
`run_tool(args, *, timeout, cwd, cpu_seconds, ok_codes, on_line) -> CompletedProcess[bytes]` instead of
`subprocess`. It runs an argument list (never a shell) with no stdin and captured output, in a
new process group. After `timeout` (default `tool_timeout_seconds`) it kills the whole
process tree (`killpg` on POSIX, `taskkill /T` on Windows) and raises `ToolTimeoutError`. Each
call runs with a private `HOME` and `TMPDIR` inside a temporary directory under `cwd` (or the
system temp dir), removed afterwards. On Linux, when `CONVERTLY_TOOL_MEMORY_LIMIT` is set (the
worker sets it), the program starts under `prlimit` with an address-space limit and a CPU limit
equal to the timeout; the CPU limit counts all of the program's threads, so a multithreaded tool
can hit it before the wall timeout, unless it gets its own `cpu_seconds`. With `on_line` the lines of
its stdout arrive while it runs. A tool killed for memory fails with a message naming the limit;
elsewhere (Windows, macOS: the CLI) no limits apply. A
program that is not installed raises `MissingToolError`; a non-zero exit raises
`ConversionFailedError` with the end of its stderr.

**Finding a program** (`framework/programs.py`): `locate("ffmpeg")` looks at its setting
(`CONVERTLY_FFMPEG_PATH`; leading nowhere, it is an error, not a reason to look further), then PATH
(never the current folder), then convertly's own copy, which `convertly install` makes in the user's data
folder. Core holds no download code.

**Video** (`converters/media/`): `video`, `animation` (from gif) and `soundtrack` share `MediaConverter`.
The input is untrusted, so ffmpeg gets the demuxer of the detected format and may open only local files: a
playlist that poses as a video reads nothing else. `CONVERTLY_MAX_MEDIA_SECONDS` limits the part that is
converted and `CONVERTLY_MEDIA_TIMEOUT_SECONDS` each run. They are `slow` converters, so in the services
they run on `worker-slow`.

**Audio** (`converters/media/audio.py`): `audio` shares that base too, but keeps the tags and the cover by
default. Formats that share a container are told apart by what is inside (`formats/containers.py`): `alac`
from `m4a` by the codec, `mka` from `mkv` and `wma` from `wmv` by having no video. `aac` and `mp3` differ in
the layer bits of the first frame, which is looked up after an ID3 tag.

**Raster images** share Pillow decoding, orientation and pixel mode handling in `converters/raster.py`.
PSD conversions read the flattened composite. `formats/bmff.py` reads the container brands used to
distinguish AVIF and HEIC images from MP4. `converters/heic.py` registers separate HEIC converters for
raster images, WebP and PDF. They reuse the existing conversion code and register the `pillow-heif`
plugin when conversion starts. The `heif` extra installs the plugin and `all` includes it, so the CLI
and workers get HEIC support with their other converters. Availability follows the plugin requirement
for HEIC pairs only.

## What the services share

The API and the worker never import each other, so what both must agree on lives in core, as
plain Python with no Redis, web or queue import. Most of it is in `infra/`:

- **`validate_conversion(source, target, options) -> CheckedConversion`** (`engine/conversion.py`): the
  checks `convert()` makes before it touches a file (find the converter, its requirements,
  the options with the target as context). It returns the `target`, the `converter` name and
  `options`: the validated values as JSON, defaults included. The API calls it before queuing a
  job, so a bad target or option is a `400` instead of a failed conversion. Raises
  `UnsupportedConversionError`, `MissingToolError` or `InvalidOptionsError`. The API passes
  `check_requirements=False`: its image has no system tools, so it asks the live workers'
  heartbeats which converters can run instead.
- **`plan_conversion(src, target, options, out_dir=, overwrite=) -> ConversionPlan`** (same module): a
  dry run. It runs the same checks, then returns the source and target formats, the converter,
  the validated options and the output path, without converting anything (the CLI's `--dry-run`).
- **`UnsupportedConversionError`** carries `source`, `target` (canonical formats, or None when a
  name is unknown), `possible` (the available targets of `source`, sorted) and `suggestions`
  (close matches for an unknown name). `possible` includes the source format itself, as
  same-format targets are kept; the CLI removes it when it lists what a file can become.
- **`framework/catalog.py`**: the lookups the CLI help, its errors and its picker read, so no
  format list is copied elsewhere. `targets_for(source)` and `sources_for(target)` return
  `Target(format, converter, reason)` entries, available ones first, where `reason` is what is
  missing on this machine (None when the conversion works). `format_names()` maps every name
  and alias to its canonical name, and `suggest_format(text)` gives the close matches.
- **`Storage`** (`infra/storage.py`): the abstract base class for file contents, and `LocalStorage` on
  `STORAGE_DIR`. Blobs are content-addressed (`blobs/ab/cd/<sha256>`), staged under `tmp/`
  and moved into place with an atomic rename; `work/<conversion id>/` holds a job's output.
  `save_file` keeps the staged copy when the blob already exists, and the caller calls
  `finish_save` once the blob's reference is taken: it puts the copy in place if the scheduler
  deleted the blob meanwhile. The scheduler deletes a blob with `detach` (moved aside first,
  put back if the blob was taken again).
- **`infra.keys`** and **`infra.records`**: Redis key names and the `FileRecord` / `ConversionRecord`
  hash encodings (times in epoch milliseconds), see [redis-keys.md](redis-keys.md).
- **`infra.logs`**: the `request_id` context variable and the log format that prints it, so one
  request id shows up in API and worker log lines. `engine.jobs.CONVERT_TASK` is the queue task name.

**Batches** (`engine/batch.py`, `engine/batch_events.py`) plan many conversions before running any.
`plan_batch()` returns a `BatchPlan`: one `BatchItem` per input, in order, with its output path and
options, or an `outcome` saying why it will not run (`Skipped`: unsupported, same format, unknown
format, exists, up to date; `Failed`: unreadable, invalid, too large, a missing tool, or an existing
output without a flag, `output_exists`). An output never lands on an input: it is numbered like a
clash. With `in_place=True` (`--replace`) every planned item has `in_place` set, and a file already
in the target format is re-encoded rather than skipped, its output being the file itself; the CLI
writes it elsewhere first and moves the original to the trash (`ItemFinished.trashed`), core never
removes an input. The runner (the CLI's) converts `plan.todo` with `convert()` and emits
events: `planned_events()` first for the items already decided, then per item started, progress and
finished, and last `BatchFinished`, whose counts come from `Tally`. Events are Pydantic models so they
can cross a process boundary; a listener that raises is logged by `guarded_listener()` and never fails
the batch. They are exported from `convertly_core.engine`, not from `convertly_core`.

## Files

| Path (under `src/backend/core/convertly_core/`) | Responsibility |
|---|---|
| `__init__.py` | Public API |
| `engine/conversion.py` | `convert()`: preflight → find → validate → run → zip → place; progress start/done. `validate_conversion()` for the API, `plan_conversion()` for dry runs |
| `engine/jobs.py` | `Job` (queue message), `run_job()`, the task name `CONVERT_TASK` |
| `engine/batch.py` | `plan_batch()`: turns many inputs and one target into a `BatchPlan` of `BatchItem`s, each either to convert or with an `outcome` (`Skipped` or `Failed`); output names come from a `--name` template |
| `engine/zip_input.py` | A zip batch's input: `open_zip`, `list_entries` (refuses names that escape the folder, bombs and zips over the limits; skips links and encrypted entries; drops folders and junk) and `extract_entry` (never past an entry's declared size: `zipfile` stops there, and a lying header fails its CRC check as `invalid_input`). Pure, so the CLI could reuse it |
| `engine/batch_events.py` | The batch events (`ItemStarted`, `ItemProgress`, `ItemFinished`, `BatchFinished`), `planned_events()`, the `Tally` counter and `guarded_listener()` |
| `infra/storage.py` | `Storage` abstract base class, `LocalStorage`, `sha256_file` |
| `infra/keys.py` | Redis key names |
| `infra/records.py` | `FileRecord`, `ConversionRecord`, `ConversionStatus`: Redis hash encoding |
| `infra/logs.py` | `request_id` context variable, `configure_logging` |
| `framework/progress.py` | `Progress`, `ProgressCallback` |
| `errors.py` | Error family with stable codes |
| `core_settings.py` | `CoreSettings` (`temp_dir`, `max_input_size`, `max_image_pixels`, `tool_timeout_seconds`, `max_media_seconds`, `media_timeout_seconds`, `ffmpeg_path`; from `CONVERTLY_*` env, `.env`, `convertly.toml`) and its `core_settings` singleton, built on import; what the engine and the CLI read |
| `settings.py` | The service `Settings` (API, worker, scheduler), which composes `CoreSettings` as `settings.core`, and its `settings` singleton, built on import; the engine never imports it |
| `framework/models.py` | `ConverterOutput` (from a converter), `ConversionResult` (to the caller) |
| `framework/options.py` | Shared option config (kebab-case aliases, form titles), option types, the option groups `Resizable` and `StripMetadata` |
| `formats/base.py` | `Format`, `TextFormat`, the format registry, `normalize_format` |
| `formats/detection.py` | `detect_format`: content first, extension for text |
| `formats/bmff.py` | ISO media brand detection shared by AVIF, HEIC and video format sniffers |
| `formats/parsing.py` | Safe parsers for YAML, XML and property lists, shared by `check_text` and the structured converter |
| `formats/image.py`, `audio.py`, `video.py`, `document.py`, `archive.py`, `text.py`, `data.py` | Built-in formats by family (`zip` is an archive: a batch's input, never converted) |
| `formats/ole.py` | Reads the stream names of an OLE2 file, so `Xls` tells an Excel workbook from other OLE files |
| `framework/converter.py` | `Converter` base: fields are options; `run()` wraps `_convert()` |
| `framework/registry.py` | `register`, `find`, `supported`, `unavailable`, `describe` |
| `framework/catalog.py` | `Target`, `targets_for`, `sources_for`, `format_names`, `suggest_format`: the lookups the CLI and its picker use; `catalog()` and `resolve()` for `convertly formats` |
| `framework/catalog_schemas.py` | The Pydantic models of the public catalog shape (`Catalog`, `FormatRow`, `ConverterInfo`, `OptionInfo`), with no logic |
| `framework/requirements.py` | `Requirement`, `Module` (a Python module from an extra), `Program` (an external program) |
| `framework/programs.py` | `locate()`: where an external program is, from its setting, PATH or convertly's own copy |
| `framework/process.py` | `run_tool()`: run an external program with a timeout that kills its process tree |
| `converters/media/` | `VideoConverter`, `AnimationConverter`, `SoundtrackConverter`, `AudioConverter` on `MediaConverter`: video, gif, soundtracks and audio with ffmpeg |
| `converters/structured.py` | `StructuredDataConverter`: JSON, YAML, TOML, XML and property lists through plain Python data (`[structured]` extra) |
| `converters/data/` | `DataConverter`: tables between CSV, TSV, JSON, JSON Lines, XLSX, XLS, ODS, Parquet, Feather, HTML, Markdown, XML and SQLite, through pandas DataFrames (`[data]` extra); `ods.py` is our own ODS writer, `extents.py` counts a spreadsheet's cells from its XML so that `max_table_cells` is checked before calamine reads it |
| `converters/image.py` | `ImageConverter`: raster formats with Pillow (`[image]` extra) |
| `converters/svg.py` | `SvgConverter` renders SVG and SVGZ through CairoSVG (`[svg]` extra). Both worker queues include native Cairo so large inputs can run on the slow queue. PDF keeps vector paths and WebP uses the same optimizer as PDF pages. |
| `converters/raster.py` | Shared Pillow decoding, orientation, resize and pixel mode handling |
| `converters/heic.py` | HEIC conversion to and from raster formats, plus WebP and PDF output (`[heif]` extra) |
