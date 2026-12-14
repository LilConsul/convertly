# Human-readable labels in the format catalog

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-14 | 2026-12-14 | [Denys Shevchenko](https://github.com/LilConsul) |

Issue: https://github.com/LilConsul/convertly/issues/108

## Why

`GET /api/v1/formats` returns only machine keys (`jpg`, `image`, `strip_metadata`). Clients make
up their own display names, and they drift: the frontend keeps a second registry of labels in
`src/frontend/src/lib/fileFormats.ts`, one screen says both "JPEG" and "JPG", and categories,
converters, options and choices have no label at all. The backend becomes the single source of
truth for display names.

## Goals

- Every format, target, category, converter, option and choice in the catalog has a `label`.
- A new format, category, converter or option gets a sensible label with no extra code.
- The CLI (`convertly formats`) uses the same labels where it shows names to people.

## Non-goals

- Frontend changes. Dropping `labelOfFileFormat` and using API labels everywhere (the upload
  dropzone included) is a follow-up FE issue.
- Translation / i18n.

## Anti-goals

- Keys change. `format`, `category`, `name` and choice values stay lowercase snake_case: clients
  send them to the API and type them in the CLI.
- A label table kept apart from what it describes (the drift we are removing).

## Approaches considered

1. **Labels declared next to what they describe, with defaults** (chosen). Little code, new
   things are labelled automatically; the rules live in a few places.
2. One `labels.py` mapping for everything. Easy to review, but it is the same drift problem
   moved to the backend, and a forgotten entry fails silently.
3. Required labels, no defaults, enforced by a test. Nothing ever slips through raw, but every
   format and option carries boilerplate.

Choices: `choices: list[str]` becomes `list[{value, label}]` (chosen) rather than adding a
parallel `choice_labels` dict. It is a breaking contract change, but no converter has a choice
option yet and no client reads `choices`.

## Decided

Casing convention (goes into `src/backend/AGENTS.md`, linked from the root `AGENTS.md`):

- **Formats** use their official spelling: `PNG`, `JPEG`, `WebP`, `Markdown`.
- **Everything else** (categories, converters, options, choices) uses sentence case, acronyms
  kept upper: `Strip metadata`, `Min SSIM`.

Where each label comes from:

| Thing     | Declared as                                    | Default                    | Overrides now                                              |
| --------- | ---------------------------------------------- | -------------------------- | ---------------------------------------------------------- |
| Format    | `label: ClassVar[str]` on the class            | `name.upper()`             | Jpg `JPEG`, Webp `WebP`, Webm `WebM`, Ogg `Ogg`, Md `Markdown` |
| Category  | `label=` kwarg next to `family=`               | `family.capitalize()`      | none (singular: Image, Audio, Video, Document, Text)       |
| Converter | `label: ClassVar[str]` on the class            | `name.capitalize()`        | none                                                       |
| Option    | the JSON-schema `title` (`nice_title`)         | sentence case of the field | `Field(title=...)` where needed                            |
| Choice    | `json_schema_extra=choice_labels({...})`       | sentence case of the value | none (no choice options exist yet)                         |

`nice_title` changes from Title Case to sentence case (`Strip metadata`, `Min SSIM`), and the same
function makes default choice labels. `choice_labels(...)` is a helper like `only_for(...)`.

Catalog shape (`framework/catalog_schemas.py`, built in `framework/catalog.py`):

```jsonc
FormatRow     { "format": "jpg",  "label": "JPEG", "category": "image", ... }
TargetInfo    { "format": "webp", "label": "WebP", "converter": "image", "available", "reason" }
CategoryInfo  { "name": "image",  "label": "Image" }          // new Catalog.categories, family order
ConverterInfo { "name": "image",  "label": "Image", ... }
OptionInfo    { "name": "strip_metadata", "label": "Strip metadata",
                "choices": [{ "value": "...", "label": "..." }] | null, ... }
```

`FormatsOut` inherits `Catalog`, so the API picks this up. `docs/openapi.json` and
`schema.d.ts` are regenerated (`make api-types`).

CLI: the RICH category panels use the category label instead of `category.capitalize()`;
`--json` gains the labels automatically. Format columns and PLAIN output keep keys, since that is
what people type.

## Left to the builder

- Tests: defaults and overrides per kind; every catalog entry has a non-empty label; keys unchanged.
- Where the CLI shows option names in tables, whether a label column helps (keys stay the flags).
- Commit split and the `!` / `BREAKING CHANGE:` footer for the `choices` change.

## Process

Branch `denys/feat/be/labels` from `master`; `make check` passes; open the FE follow-up issue.
