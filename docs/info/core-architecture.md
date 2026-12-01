# Core architecture: `convertly_core`

| Status | Updated | Design by |
|:--|:--|:--|
| Current | 2026-11-30 | [Denys Shevchenko](https://github.com/LilConsul) |

What the conversion engine looks like today and how its parts depend on each other.
To add formats, converters or options, see [How to extend the core](../howto/extend-core.md).

The core holds only the logic that the **CLI and the API both reuse**: format detection, the
converter framework, option validation, and one entry point, `convert()`. Its only hard
dependencies are `pydantic` and `pydantic-settings`. Conversion libraries (Pillow, ...) come
from optional extras and are imported inside `_convert`, never at import time.

## Dependency diagram

Read it top to bottom: an arrow `A → B` means "A imports B", and every arrow points down,
so there are no cycles. (The registry also imports `converters/` lazily, the first time
it is asked for a converter, so nothing depends on import order.)
An arrow into the "Building blocks" box means the module uses those blocks. `errors` and
`settings` are used by nearly every module, so their arrows are left out.

```mermaid
%%{init: {"flowchart": {"curve": "linear", "nodeSpacing": 50, "rankSpacing": 60}}}%%
flowchart TB
    cli["<b>convertly_cli</b><br/><small>convertly command</small>"]
    api["<b>convertly_api</b><br/><small>FastAPI</small>"]

    engine["<b>engine</b><br/><small>convert()</small>"]
    converters["<b>converters/</b><br/><small>ImageConverter</small>"]
    framework["<b>framework/</b><br/><small>Converter · registry · requirements</small>"]

    subgraph L4["Building blocks"]
        options["<b>options</b><br/><small>Quality · Dimensions · Resizable</small>"]
        models["<b>models</b><br/><small>ConverterOutput · ConversionResult</small>"]
        formats["<b>formats/</b><br/><small>Format · detect_format()</small>"]
    end

    subgraph L5["Foundation · used by nearly every module"]
        errors["<b>errors</b><br/><small>ConvertlyError + codes</small>"]
        settings["<b>settings</b><br/><small>CoreSettings</small>"]
    end

    cli --> engine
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

    class cli,api consumer
    class engine entry
    class converters plugin
    class framework core
    class options,formats,models block
    class errors,settings base

    style L4 fill:transparent,stroke:#a1a1aa
    style L5 fill:transparent,stroke:#d4d4d8,stroke-dasharray:4 3
```

`errors`, `settings` and `models` import nothing from the core; `formats` only imports
`errors`. The public API (`convertly_core/__init__`) re-exports `convert`, the errors,
`Converter`, `register`, the two result models and `Resizable`.

What the consumers use:

| Consumer | Uses |
|---|---|
| CLI | `engine.convert` (with `options_are_strings=True`), `registry.supported/unavailable/describe`, `errors` (exit codes), `options.kebab` |
| API | `registry.supported` (more to come: `convert`, `describe`, error codes → HTTP status) |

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
    Engine->>Conv: run(src, "jpg", work_dir)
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

## Files

| Path (under `src/backend/core/convertly_core/`) | Responsibility |
|---|---|
| `__init__.py` | Public API |
| `engine.py` | `convert()`: preflight → find → validate → run → zip → place |
| `errors.py` | Error family with stable codes |
| `settings.py` | `temp_dir`, `max_input_size`, `max_image_pixels`; read from `CONVERTLY_*` env, `.env`, `convertly.toml` |
| `models.py` | `ConverterOutput` (from a converter), `ConversionResult` (to the caller) |
| `options.py` | Shared option config (kebab-case aliases, form titles), option types, `Resizable` |
| `formats/base.py` | `Format`, `TextFormat`, the format registry, `normalize_format` |
| `formats/detection.py` | `detect_format`: content first, extension for text |
| `formats/image.py`, `media.py`, `document.py`, `text.py` | Built-in formats by family |
| `framework/converter.py` | `Converter` base: fields are options; `run()` wraps `_convert()` |
| `framework/registry.py` | `register`, `find`, `supported`, `unavailable`, `describe` |
| `framework/requirements.py` | `Requirement`, `Module` (a Python module from an extra) |
| `converters/image.py` | `ImageConverter`: raster formats with Pillow (`[image]` extra) |
