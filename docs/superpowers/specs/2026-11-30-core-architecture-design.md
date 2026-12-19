# Convertly Core: Architecture Design

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-11-30 | 2026-12-19 | [Denys Shevchenko](https://github.com/LilConsul) |

Parent doc: `2026-11-30-convertly-design.md` (project design: formats, WebP optimizer, PDF fidelity)
Scope: the shape of `convertly_core` only. It does not cover individual converter algorithms
(WebP search, fidelity scoring) or the CLI, API, worker and frontend, except where they call
the core.

## 1. Intent

`convertly_core` is the one engine that the CLI, the API and the worker all call. The
project design promises two things that the current scaffold can't yet deliver:

- **Adding a format means adding one self-contained piece of the core**, with no CLI or API
  changes.
- **No logic is duplicated** between the interfaces.

The current registry (`(source, target) -> Callable[[Path, Path], None]`) can't carry
options (quality, password, target size), return reports (WebP savings, PDF fidelity),
produce several outputs (PDF pages), say whether a conversion is actually available
(ffmpeg missing), or tell errors apart (wrong password vs. unsupported). This design
replaces it.

The team is currently working on the core and its architecture only. Converters are filled
in afterwards, tier by tier.

## 2. Goals, non-goals, anti-goals

**Goals**
- One converter class per conversion "idea". Its Pydantic fields are its options, so
  creating an instance *is* validating the options.
- Options, results, reports and jobs are Pydantic models. The API uses them as request and
  response bodies, the worker as queue payloads, and the frontend renders forms from their
  JSON schema.
- Shared behaviour (error wrapping, tool checks, output checks, zipping) lives in the base
  class and the engine. Converters implement only `_convert()`.
- Only conversions that will actually work are listed (tools and libraries present).
- One error family with stable codes, mapped to exit codes and HTTP statuses at the edges.

**Non-goals**
- A conversion graph or automatic chaining (see Approaches).
- Async or streaming APIs in the core. The core is synchronous and works on file paths.
- Queue, HTTP or CLI code in the core.

**Anti-goals** (failure even if it technically works)
- Adding a format requires touching the CLI, the API or the frontend.
- The core imports FastAPI, Click or a queue library.
- A password appears in logs, error messages or API responses.
- A converter silently produces wrong or empty output instead of raising an error.
- An option the user passed is silently ignored. Unknown options must be rejected.

## 3. Constraints

- Python 3.14, uv workspace in `src/backend`. The core is the `convertly-core` member with
  module `convertly_core`.
- Pydantic 2.14 and pydantic-settings 2.16 (already in `uv.lock` through FastAPI). Both
  become direct dependencies of `convertly-core`. Pydantic is not a web dependency, so the
  core stays web-free.
- Heavy conversion libraries (Pillow, pandas, pikepdf and so on) and external programs
  (ffmpeg, pandoc, LibreOffice) may be missing on a given machine. The core must still
  import and must list only what works.
- Must run on Windows (developer machines) and Linux (Docker).
- ruff rules already configured at the workspace root: E, F, W, I, B, UP, SIM, RUF.

## 4. Approaches considered

| | Approach | Trade-off | Verdict |
|---|---|---|---|
| A | Keep function registry, add `(src, dst, options) -> Result` | Smallest change, but metadata (sources, targets, required tools, options model) gets bolted onto decorators and shared logic (PDF password handling) is copy-pasted | Rejected |
| **B** | **Converter classes that are Pydantic models, registered explicitly by name, shallow inheritance** | A bit more structure up front; shared options and code live in parent classes; schema, validation and serialization come from Pydantic | **Chosen** |
| C | Conversion graph: converters are edges, the core finds a path | More pairs for free, but quality loss compounds over hops, it's unclear which hop an option applies to, reports and errors are muddy, and tests explode | Rejected. Explicit composition (one converter calling another) covers the real cases |

Chosen in conversation: B. The team asked for OOP plus Pydantic, with Pydantic used as fully
as it can be.

## 5. Design

### 5.1 Package layout

Grouped by responsibility. Each package's `__init__` re-exports its public names, and the
tests in `core/tests/` mirror the same folders.

```
convertly_core/
  __init__.py          public API: convert, run_job, Job, Converter, register, errors, results
  engine.py            convert(), run_job(): the only entry points callers use
  errors.py            ConvertlyError hierarchy
  settings.py          CoreSettings (pydantic-settings)

  formats/             what a file is
    catalog.py         Format catalog, aliases, normalize_format()
    detection.py       detect_format() by magic bytes

  options/             how converter options are declared and validated
    config.py          OPTION_CONFIG shared by every options model, kebab(), nice_title()
    types.py           reusable annotated types (Quality, Ssim, Dimensions, PageRange, Password, ...)
    mixins.py          option groups shared across branches (OptionGroup, Resizable)

  framework/           the plumbing for writing converters
    converter.py       Converter base class (run() template method)
    requirements.py    Program / Module requirements
    registry.py        @register, find(), supported(), unavailable(), describe()

  models/              data handed around
    results.py         ConverterOutput, ConversionResult, report models
    jobs.py            Job model, discriminated union over all converters

  converters/          implementations only, one module (or subpackage) per family:
                       image.py, webp.py, data.py, pdf/, document.py, media/;
                       __init__ imports them all
  optimize/            WebP quality search (used by webp.py and pdf/), added later
  fidelity/            PDF to Markdown fidelity checks, added later
```

### 5.2 Converter base class

```python
class Converter(BaseModel, ABC):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        validate_default=True,
        defer_build=True,                       # build validators on first use: fast CLI start
        use_attribute_docstrings=True,          # field docstring -> description
        alias_generator=AliasGenerator(validation_alias=kebab),   # min_ssim <- "min-ssim"
        validate_by_name=True,
        validate_by_alias=True,                 # both spellings accepted
        field_title_generator=nice_title,       # "min_ssim" -> "Min SSIM" for the form
        model_title_generator=lambda cls: cls.name.upper(),
    )

    # metadata, never options
    name: ClassVar[str]
    sources: ClassVar[frozenset[str]]
    targets: ClassVar[frozenset[str]]
    requires: ClassVar[tuple[Requirement, ...]] = ()

    def run(self, src: Path, target: str, out_dir: Path) -> ConversionResult:
        """Template method. Not overridden by subclasses."""
        # 1. check requirements -> MissingTool
        # 2. call self._convert(...)
        # 3. let ConvertlyError through; wrap any other exception in ConversionFailed
        # 4. check that every output exists and is non-empty -> ConversionFailed

    @abstractmethod
    def _convert(self, src: Path, target: str, out_dir: Path) -> ConversionResult: ...
```
Subclasses mark their implementation with `@typing.override`.

**Rules**
- Every piece of metadata is a `ClassVar`. Every Pydantic field is a user-facing option with
  a default and an attribute docstring. The docstring becomes the description used by the
  CLI help and the web form.
- Inheritance is at most 3 levels below `Converter`. Options shared across branches use small
  mixin models (for example `Resizable`, which both image and video converters use) instead
  of a deeper tree.
- A subclass exists when a target needs **its own options or its own behaviour**. A different
  format with the same options doesn't need one.
- Parent and child never claim the same `(source, target)` pair. The registry raises an
  error at import if two classes do.
- Instances are frozen and created per conversion. Internal working state uses
  `PrivateAttr`.
- Heavy libraries are imported inside `_convert` or a helper, never at module top level, so
  the core imports even when they are missing.

**Planned tree** (filled in by tier; the core work only builds the base classes and one
converter as proof)

```
Converter
├── ImageConverter        raster -> png/jpg/gif/bmp/tiff    quality, strip_metadata, (Resizable)
│   └── WebpConverter     raster -> webp                    + mode, min_ssim, target_size
├── DataConverter         csv/json/xlsx <-> csv/json/xlsx   delimiter, sheet, encoding
├── PdfConverter (base, not registered)                     password: SecretStr | None; open_pdf()
│   ├── PdfToImageConverter  pdf -> png/jpg/webp            + dpi, pages
│   └── PdfToTextConverter   pdf -> txt/md                  + check_fidelity
├── DocumentConverter     docx/html/md/odt/txt -> ...       requires pandoc
└── MediaConverter (base, not registered)                   requires ffmpeg
    ├── VideoConverter    + crf, fps, (Resizable)
    └── AudioConverter    + bitrate, sample_rate
```

**Composition instead of graph:** `PdfToImageConverter` renders pages and, for `webp`,
hands each page to the WebP optimizer in `optimize/`. It calls the optimizer as a function
and does not go through the registry.

### 5.3 Reusable types (`types.py`)

Validation lives on types, so converter fields stay one line each:

```python
Quality    = Annotated[int, Field(ge=1, le=100)]
Ssim       = Annotated[float, Field(ge=0.5, le=1.0)]
Dimensions = Annotated[tuple[int, int], BeforeValidator(parse_dims)]   # "800x600"
PageRange  = Annotated[list[int], BeforeValidator(parse_pages)]        # "1-3,5"
Bitrate    = Annotated[str, Field(pattern=r"^\d+k$")]
FormatName = Annotated[str, AfterValidator(normalize_format)]          # "JPEG" -> "jpg"
```
`ByteSize` (for "200KB") and `SecretStr` come from Pydantic itself. Parsers accept both a
raw string (CLI) and the already-typed value (API JSON).

The custom types also define how they look in the schema and in JSON output:
- `WithJsonSchema` makes the frontend see `Dimensions` and `PageRange` as strings with a
  pattern and an example ("800x600", "1-3,5"), not as a tuple or array.
- `PlainSerializer` turns them back into those strings when dumped, so a CLI value, an API
  value and a queued value all look the same.
- `FormatName` is written with the pipeline API:
  `validate_as(str).str_strip().str_lower().transform(normalize_format)`. The pipeline API
  is still experimental in 2.14, so it is used **only inside `types.py`**. If it changes, one
  line changes, and an `AfterValidator` is the drop-in fallback.
- List types such as `PageRange` use `Field(fail_fast=True)`, so a bad page list reports its
  first error instead of hundreds.

**Validators**
- `@model_validator(mode="after")` is used only for rules that involve two options together.
  For example, WebP `mode="lossless"` together with `target_size` is rejected.
- **Context-aware validation:** the engine validates options with
  `cls.model_validate(options, context={"source": fmt, "target": target})`. A
  `field_validator` can then use `info.context` to apply rules that depend on the target
  format. For example, `ImageConverter` rejects `quality` when the target is `png`, because
  PNG is lossless. This is how one class serves many targets without accepting options that
  are meaningless for one of them.

**"Not passed" vs. "none"**
- An option can default to `MISSING` (stable in `pydantic` since 2.14). That means the user
  didn't pass it, which is different from an explicit `None`. The converter then resolves it
  from `CoreSettings` at run time. `min_ssim` falls back to `settings.default_min_ssim` this
  way, so changing the setting changes the default without touching the class.
- Fields that are still `MISSING` are left out of dumps automatically.

**Retiring options:** an option being phased out uses `Field(deprecated="use X instead")`.
Callers get a warning, and it's marked deprecated in the JSON schema.

### 5.4 Formats (`formats.py`)

There's no central list: **each format is a class that registers itself** when defined,
just as converters register through `@register`. Adding a format means adding one class.

```python
class Png(Format):                       # formats/image.py
    extensions = (".png",)
    mime = "image/png"
    magic = (b"\x89PNG\r\n\x1a\n",)      # simple case: declare the prefixes

class Webp(Format):
    extensions = (".webp",)
    mime = "image/webp"
    @classmethod
    def sniff(cls, head, path):          # tricky case: override the check
        return head.startswith(b"RIFF") and head[8:12] == b"WEBP"
```

- **Class attributes:**
  - the name defaults to the lowercased class name;
  - `aliases` (`jpeg`, `tif`, ...);
  - `compressed`, which decides whether zipping stores or deflates;
  - `priority`: higher priorities are checked first, and loose checks run last.
- **Duplicates fail early:** a name or alias that's already registered raises an error when
  the class is defined.
- **Shared bases:** `class Family(Format, abstract=True)` is never registered. `TextFormat`
  covers text formats. `ZipFormat` covers ZIP containers that are identified by their
  members (DOCX, XLSX, ODT), with `priority = 1`.
- **Grouped by family:** `formats/image.py`, `document.py`, `media.py` and `text.py`, all
  imported by `formats/__init__`.
- **`detect_format(path)` decides by content.** It asks every binary format to `sniff` the
  first 4 KB, strictest first:
  - Content wins over the extension.
  - Text formats (csv, json, md, html, txt) are picked by extension, then confirmed: the file
    must be valid UTF-8 and pass `check_text` (for example, `json.loads` for JSON).
  - If nothing matches, it raises `InvalidInput`.
- No libmagic, because it's painful on Windows.

### 5.5 Registry (`registry.py`)

- `@register` is a class decorator. It validates the class (it has `name`, `sources` and
  `targets`, and isn't abstract) and refuses duplicate names or duplicate pairs.
- `converters/__init__.py` imports every converter module. The registry's public functions
  call a private `_load()` once, so callers never worry about import order.
- `classes()` returns all registered classes. `find(source, target)` returns the class or
  raises `UnsupportedConversion`.
- `supported()` returns the available `(source, target, converter_name)` entries. Today's
  CLI and API `formats` keep working with a one-line change.
- `unavailable()` returns entries whose requirements are missing, each with its reason (for
  `convertly formats --all`).
- `describe(name)` returns the converter's JSON schema for the frontend.
- Requirements are small frozen objects in `requirements.py`, one per kind of dependency:
  ```python
  class Requirement(ABC):
      @abstractmethod
      def missing_reason(self) -> str | None: ...   # None = available

  @dataclass(frozen=True)
  class Program(Requirement):
      setting: str                 # name of the CoreSettings field holding the path
      # missing_reason(): shutil.which(getattr(settings, setting))
      #   -> "ffmpeg not found (set CONVERTLY_FFMPEG_PATH)"

  @dataclass(frozen=True)
  class Module(Requirement):
      module: str
      extra: str                   # convertly-core extra that installs it
      # missing_reason(): importlib.util.find_spec(module)
      #   -> "Pillow not installed (install convertly-core[image])"
  ```
  For example, `MediaConverter.requires = (Program("ffmpeg_path"),)` and
  `ImageConverter.requires = (Module("PIL", extra="image"),)`.
- Each requirement knows how to check itself and how to explain a failure, so `unavailable()`
  and `MissingTool` show an actionable message.
- Program paths come from settings, so a non-default ffmpeg location works.
- A new kind of requirement (for example a minimum ffmpeg version) is a new subclass. The
  registry and the engine don't change.
- Results are cached for the life of the process.

### 5.6 Jobs and the discriminated union (`jobs.py`)

```python
AnyConverter = Annotated[
    Union[*(Annotated[c, Tag(c.name)] for c in registry.classes())],
    Discriminator(converter_tag),        # dict -> v["converter"], instance -> v.name
]

class Job(BaseModel):
    id: UUID = Field(default_factory=uuid.uuid7)   # time-ordered job ids (3.14)
    src: FilePath
    target: FormatName
    converter: AnyConverter
    out_dir: DirectoryPath | None = None
```

- The union is built after the registry loads and is exposed as
  `registry.job_adapter()` and the `Job` model, both built lazily and cached.
- The input dict carries `"converter": "<name>"`. The base class has a
  `model_validator(mode="before")` that removes that key, so `extra="forbid"` doesn't reject
  it. A computed `converter` field puts it back on dump, so a dump/validate round trip is
  lossless.
- A `Job` `model_validator` checks that the detected source format and `target` form a pair
  the chosen converter supports.
- **Secrets across the queue:** `SecretStr` dumps as `**********` by default. A
  `field_serializer` on secret fields reveals the value only when
  `info.context == {"reveal_secrets": True}`. Only the API (to enqueue) and the worker pass
  that context. Logs and API responses never do.

### 5.7 Engine (`engine.py`)

```python
@validate_call(validate_return=True)
def convert(
    src: FilePath,
    target: FormatName,
    options: dict[str, Any] | None = None,
    out_dir: Path | None = None,
    overwrite: bool = False,
) -> ConversionResult: ...

def run_job(job: Job) -> ConversionResult: ...
```

`convert()` does the following, in order:
1. Detects the source format and checks the size limit from settings.
2. Finds the class with `registry.find`.
3. Validates the options with `cls.model_validate(options, context=...)`, or with
   `cls.model_validate_strings(options, context=...)` when the caller passes
   `options_are_strings=True` (the CLI). A `ValidationError` becomes `InvalidOptions`,
   which carries `errors(include_url=False)`: a list of field locations and messages.
4. Creates a per-conversion work directory under `settings.temp_dir` and calls
   `instance.run(src, target, work_dir)`.
5. If the converter produced more than one file, zips them into `<stem>.zip` and keeps the
   individual names in `result.files`. Already-compressed outputs (images, media) are
   stored as-is (`ZIP_STORED`); text outputs are compressed (`ZIP_DEFLATED`).
6. Moves the final file into place with `Path.move()` (3.14). The output appears only
   once it's complete, never half-written. The work directory is then removed, even on
   failure.

`run_job` is the same flow, starting from an already-validated `Job`. The CLI calls
`convert`. The API calls `convert` synchronously now, and builds a `Job` for the worker
later.

**Output naming:** the default output is `<out_dir or src.parent>/<stem>.<target>`. If that
file exists and `overwrite` is false, the engine raises `OutputExists`.

**How the CLI passes options without per-format code (Click):** the CLI is built with
**Click**, not Typer. The `convert` command declares only its fixed parameters (input,
`--to`, `-o`, `--overwrite`). It is set up with
`context_settings={"ignore_unknown_options": True, "allow_extra_args": True}`, so every other
`--kebab-name value` pair (for example `--min-ssim 0.95 --dpi 200 --password ...`) is
collected into a dict of strings and handed to the core with `options_are_strings=True`.
The core validates it with `model_validate_strings`, and the kebab-case aliases from 5.2
match the flag names. If a flag doesn't belong to the chosen converter, the core rejects it
and names it. Adding a converter never changes the CLI. Per-conversion help
(`convertly formats webp`) is printed from `registry.describe(name)`, using the field titles
and descriptions.

### 5.8 Results and reports (`results.py`)

```python
class WebpReport(BaseModel):
    kind: Literal["webp"] = "webp"
    original_size: ByteSize
    new_size: ByteSize
    mode: Literal["lossy", "lossless"]
    quality: int | MISSING = MISSING          # absent from JSON for lossless
    ssim: float
    @computed_field
    def saved_percent(self) -> float: ...

class FidelityReport(BaseModel):
    kind: Literal["fidelity"] = "fidelity"
    text_match: float
    structure: dict[str, StructureCount]   # e.g. {"tables": {"source": 5, "result": 4}}
    order_ok: bool
    warnings: list[str]
    disclaimer: str = "Similarity estimate, not a guarantee."

Report = Annotated[WebpReport | FidelityReport, Field(discriminator="kind")]

class ConversionResult(BaseModel):
    output: Path                  # the single file to hand back (zip if several)
    files: list[str] = Field([], exclude_if=lambda v: not v)   # zip members; omitted if none
    source_format: str
    target_format: str
    converter: str
    report: Report | None = None
    def summary(self) -> str: ...  # one line for the CLI
```

New report kinds are added to the `Report` union as features land.

### 5.9 Errors (`errors.py`)

The core only defines the classes and their `code`. The CLI and the API each keep one table
that maps codes to exit codes or HTTP statuses.

| Class | code | Suggested CLI exit | Suggested HTTP |
|---|---|---|---|
| `ConvertlyError` (base) | `error` | 1 | 500 |
| `UnsupportedConversion` | `unsupported` | 2 | 415 |
| `InvalidOptions` (carries field errors) | `invalid_options` | 2 | 422 |
| `InvalidInput` (unrecognised or corrupt file) | `invalid_input` | 3 | 400 |
| `InputTooLarge` | `input_too_large` | 3 | 413 |
| `OutputExists` | `output_exists` | 3 | 409 |
| `PasswordRequired` | `password_required` | 4 | 422 |
| `WrongPassword` | `wrong_password` | 4 | 422 |
| `MissingTool` | `missing_tool` | 5 | 503 |
| `ConversionFailed` | `conversion_failed` | 6 | 500 |

Error messages never include option values from `SecretStr` fields. Messages are built
from **template strings** (PEP 750, 3.14): `raise WrongPassword(t"Cannot open {src.name}")`.
`ConvertlyError.__str__` renders the `Template` and replaces any interpolated `Secret` value
with `***`. That way, redaction happens once in the base class, not at every raise site.
The error also keeps the raw interpolation values (`error.fields`) for structured logging
and API responses.

### 5.10 Settings (`settings.py`)

```python
class CoreSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONVERTLY_")
    temp_dir: Path                     # default: system temp
    max_input_size: ByteSize = "200MB"
    max_image_pixels: int = 100_000_000   # Pillow decompression-bomb guard
    max_pdf_pages: int = 500
    tool_timeout_seconds: int = 300    # every subprocess call
    default_min_ssim: float = 0.97
    ffmpeg_path: str = "ffmpeg"
    pandoc_path: str = "pandoc"
    soffice_path: str = "soffice"
```
Read once through a cached `get_settings()`. Sources are layered through
`settings_customise_sources`, highest priority first:
1. explicit init arguments (tests);
2. `CONVERTLY_*` environment variables (Docker);
3. a `.env` file;
4. a `convertly.toml` file in the working directory (`TomlConfigSettingsSource`), for local
   use;
5. the defaults above.

### 5.11 Concurrency

- Per-page PDF work and the WebP optimizer's independent branches (lossy search and lossless
  encode) run on a `ThreadPoolExecutor` sized by `os.process_cpu_count()`.
- Page loops use `Executor.map(..., buffersize=N)` (3.14). This keeps only N pages rendered
  in memory at once, instead of rendering a 500-page PDF up front.
- Threads work here because Pillow's and pikepdf's encoders release the GIL during the heavy
  work.
- Nothing else in the core is concurrent. The worker processes give job-level parallelism.

### 5.12 Language features (Python 3.14)

Used:
- **Lazy annotations (PEP 649/749):** no `from __future__ import annotations` and no quoted
  forward references. Report models and `Job` can refer to classes defined later in the
  file. Checked: Pydantic 2.14 resolves these on 3.14.10.
- **Template strings (PEP 750):** used for error messages with secrets redacted (5.9).
- **`except A, B:` without parentheses (PEP 758):** used where the engine catches several
  library errors together.
- **No `return`, `break` or `continue` in `finally` (PEP 765):** the cleanup in `run()` and
  the engine never does this. 3.14 now warns about it.
- **`uuid.uuid7()`:** time-ordered job ids that sort by creation time, handy for queue
  listings and cleanup.
- **`Path.move()` / `Path.copy()`:** outputs are moved into place in one step (5.7).
- **`Executor.map(buffersize=)`:** keeps memory bounded on page loops (5.11).
- **From 3.12 and 3.13, also used:**
  - `type` aliases and PEP 695 generics (`class Registry[C: Converter]`);
  - `@typing.override` on `_convert`;
  - `os.process_cpu_count()`;
  - `@warnings.deprecated` for retired public functions.

Considered and not used:
- **`concurrent.interpreters` / `InterpreterPoolExecutor` (PEP 734):** C extensions such as
  Pillow and pikepdf aren't guaranteed to support sub-interpreters, and threads already work
  (5.11). Worth revisiting when those libraries announce support.
- **Free-threaded build (PEP 779):** the installed interpreter isn't free-threaded, and the
  same C-extension caveat applies.
- **`compression.zstd` and `zipfile.ZIP_ZSTANDARD`:** many unzip tools can't open zstd zip
  files yet. User downloads must open everywhere.

### 5.13 Pydantic features considered and not used

- **`pydantic_settings.CliApp`:** the CLI is Click (5.7). Running two CLI systems would be
  worse than one.
- **`pydantic.experimental.arguments_schema`:** `@validate_call` already covers validating
  `convert()`'s arguments.

### 5.14 Dependencies

`convertly-core` gets `pydantic` and `pydantic-settings` as hard dependencies. Conversion
libraries go in optional extras (`image`, `data`, `pdf`, `docs`, `all`). The workspace meta
package and the Dockerfiles install `convertly-core[all]`. A converter whose library is
missing is reported as unavailable, exactly like a missing program.

### 5.15 Testing

- **Contract tests**, parametrised over `registry.classes()`, so every new converter gets
  them for free:
  - the defaults validate;
  - the JSON schema builds;
  - a `Job` dump/validate round trip keeps the converter type and option values, including
    secrets when the reveal context is passed;
  - metadata is all `ClassVar`;
  - no class claims a pair another class already owns.
- **Engine tests:** format detection on sample files; unknown options are rejected; zipping
  of multiple outputs; `OutputExists`; each error maps to its code; an unexpected exception
  is wrapped in `ConversionFailed`.
- **Type tests:** each parser in `types.py` accepts both string and typed input and rejects
  bad values.
- Sample files live in `core/tests/samples/` and are kept tiny. Tests for converters whose
  requirements are missing are skipped with a reason, not failed.

### 5.16 Changes to existing code

- `registry.py` is rewritten. `tests/test_registry.py` is replaced by the contract and
  registry tests above.
- The CLI switches from Typer to Click. `typer` is removed from `cli/pyproject.toml` and
  `click` is added. Typer was only there because the initial scaffold added it, and it is
  itself built on Click. The `[project.scripts]` entry points at a Click group.
- CLI `formats` and API `/api/formats` switch to the new `supported()` shape.
- The first real converter, `ImageConverter` (Pillow), is built together with the core to
  prove the design end to end. `WebpConverter` and the rest follow in their own work.

## 6. Calls made by the designer (check these)

- Unknown options are an error (`extra="forbid"`), never ignored.
- Multiple outputs are always zipped by the engine. Converters never zip.
- Output never overwrites an existing file unless `overwrite=True`.
- Format detection by content uses a hand-written magic-byte table, without libmagic.
- Conversion libraries are optional extras of `convertly-core`. Missing ones make
  converters unavailable rather than breaking imports.
- Pydantic `ValidationError` never escapes the core. It's always wrapped in
  `InvalidOptions`.
- Error-to-exit-code and error-to-HTTP tables live in the CLI and the API, not the core.
- The converter name travels as a `"converter"` key that is removed on input and added back
  on dump. Classes don't use per-class `Literal` fields, because type checkers reject
  narrowing an inherited `Literal`.
- Resource limits (size, pixels, pages, subprocess timeout) live in settings from day one.
- The CLI is Click and forwards any unknown `--kebab-flag value` to the core as a string
  option. The core validates those with `model_validate_strings`, so new converters never
  need CLI changes.
- Pydantic's experimental pipeline API is used only for `FormatName`, isolated in
  `types.py`. `MISSING` is used because it's stable in 2.14.
- Template-string error messages with built-in secret redaction.
- Outputs go through a temporary work directory and are moved into place, never written
  directly to the final path.
- `ImageConverter` is built together with the core as the end-to-end proof. Everything else
  comes later.

## 7. Left to the builder

- Exact names of private helpers.
- Which PDF rendering library to use (pdf2image needs poppler; pypdfium2 doesn't). Decide
  when PDF work starts.
- The exact wording of `summary()` lines.

## 8. Open, outside the core

- The queue: the project design says RabbitMQ, while the scaffold (README, compose file,
  worker) says taskiq + Redis. The core is unaffected (`Job` is plain JSON), but the team
  should pick one before worker work starts.
