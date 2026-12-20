# Tabular data conversion (CSV, Excel, ODS, Parquet, ...)

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-19 | 2026-12-20 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

Refs #29.

## Intent

Convert tables between every common spreadsheet and data format, in the CLI, API and worker,
through one converter that reads anything into a pandas DataFrame and writes anything from it.

## Goals

- Formats (R = read, W = write): CSV R/W, TSV R/W, JSON records R/W, JSON Lines R/W, XLSX R/W,
  XLS R, ODS R/W, Parquet R/W, Feather/Arrow IPC R/W, HTML table R/W, Markdown table W,
  XML (row-based) R/W, SQLite (one table) R/W.
- Options: `delimiter`, `encoding`, `sheet`, `all_sheets`, `header`, `table`.
- Acceptance (from the issue): csv → xlsx → parquet → csv keeps values and column names; a
  multi-sheet XLSX with `all_sheets` to a flat format gives a zip of one file per sheet; a
  cp1251 CSV with `encoding=cp1251` reads correctly.

## Non-goals

- Nested or non-record JSON (the structured-data issue). XLSB, XLSM, Numbers.
- Formulas, styles, merged cells, charts: values only.
- Streaming or chunked conversion: the whole table is in memory, bounded by the cell limit.
- `describe_file` facts for `convertly info` (later).

## Anti-goals

- A silently wrong table: nested JSON that pandas turns into a "table", lost sheets, mojibake.
- Any untrusted input able to read other files, expand entities or run SQL it brings along.

## Libraries (checked 2026-12-19 on Python 3.14)

Extra `data` (into `all`): `pandas` 3.1.2, `openpyxl` 3.1.5, `python-calamine` 0.11.0,
`pyarrow` 26.0.1, `tabulate` 0.10.0, `lxml` 6.2.1. Dev only: `xlwt` (only way to generate an
XLS fixture).

Measured with 20 000 × 10 cells: odfpy writes ODS in 103 s and reads it in 7.9 s; openpyxl
writes XLSX in 2.5 s; calamine reads XLSX in 0.2 s and ODS in 0.1 s. So, unlike the issue:

- **Read** XLSX, XLS and ODS with calamine (`pd.read_excel(engine="calamine")`). No xlrd, no odfpy.
- **Write** XLSX with openpyxl; **write ODS with our own writer** (`converters/data/ods.py`):
  a zip of `mimetype` (stored, first), `META-INF/manifest.xml` and `content.xml` streamed with
  `lxml.etree.xmlfile`; cells typed as float, boolean, date or string, one `table:table`
  per sheet.
- XML only with `parser="lxml"` (blocks XXE and entity amplification; the stdlib parser expanded
  a billion-laughs file). HTML with `flavor="lxml"`.

## Approaches

- **A (chosen): pandas hub, calamine reader, own ODS writer.** Fast, two fewer libraries, small
  code we own (the ODS writer).
- B: odfpy as in the issue, ODS target on the slow queue with a cap. Rejected: minutes per
  large ODS, unmaintained since 2020, no 3.14 wheel.
- C: polars instead of pandas. Rejected: issue and team expect pandas; HTML/XML/Markdown
  writers missing.

## Builds on PR #170 (structured data)

This work starts after #170 merges, or on top of its branch. #170 already adds the `xml` format
(`formats/text.py`, well-formed check with expat) and the `structured` converter, which owns
every pair among json, yaml, toml, xml and plist. Registration allows one converter per pair and
raises on a second claim at import, so:

- We do not add `Xml`; we reuse #170's.
- `data` skips the pairs `structured` owns: `json → xml` and `xml → json` (and every same-format
  pair). A list of records between JSON and XML goes through `structured`.
- Like `structured`, `data` takes the source format from the validation context in
  `model_post_init` (stored files have no extension, so `src` cannot tell CSV from TSV).
- Both change the `all` extra in `core/pyproject.toml`: `all = ["convertly-core[image,pdf,structured,data]"]`.

## Design

### Formats (`convertly_core/formats/`)

New classes:

- `text.py`: `Tsv` (`.tsv`, `.tab`), `Jsonl` (`.jsonl`, `.ndjson`, alias `ndjson`; `check_text`
  parses each non-empty line as a JSON object), (`Xml` comes from #170).
- (Built with `master`'s `TextFormat.legacy_encodings` instead of a new flag.) `Csv` and `Tsv` set it:
  `detect_format` accepts them by extension without decoding, so cp1251 reaches the converter
  (`formats/detection.py`).
- `document.py`: `Ods` (`ZipFormat`, `mimetype` == `application/vnd.oasis.opendocument.spreadsheet`),
  `Xls` (`sniff`: OLE2 magic `D0 CF 11 E0 A1 B1 1A E1` and a directory entry named `Workbook`
  or `Book`, read by a small stdlib parser in `formats/ole.py`: header → directory sector chain
  via the FAT, entry names in UTF-16LE; at most 4 MiB of directory read, malformed → False).
- New module `formats/data.py`, a new family `class DataFormat(Format, family="data")`
  (label `Data`): `Parquet` (magic `PAR1`), `Feather` (magic `ARROW1`, alias `arrow`,
  extensions `.feather`, `.arrow`, `.ipc`), `Sqlite` (magic `SQLite format 3\0`, extensions
  `.sqlite`, `.sqlite3`, `.db`).

### Converter (`convertly_core/converters/data/`)

Package with `base.py` (the converter), `readers.py`, `writers.py`, `ods.py`, `sqlite.py`.
One `@register class DataConverter(Converter)`, `name = "data"`, `label = "Tabular data"`,
queue `fast`, `requires = (Module("pandas", extra="data"), ...)` per library it imports.
Sources: csv tsv json jsonl xlsx xls ods parquet feather html xml sqlite. Targets: the same
minus xls, plus md. Same-format pairs and `json ↔ xml` are not registered (see #170 above).

Flow: read → `dict[str, DataFrame]` (sheet name → frame; one entry for single-table formats)
→ check cells → write. Report progress at read / write.

Options (fields with attribute docstrings):

| Option | Type, default | Applies |
|---|---|---|
| `delimiter` | `str \| None`, None: `,` for csv, tab for tsv; on read None sniffs | csv/tsv read and write |
| `encoding` | `str`, `utf-8`; a BOM wins over it; unknown codec → InvalidOptions | csv/tsv/json/jsonl read |
| `sheet` | `str \| None`, None = first; digits = 0-based index, else name | xlsx/xls/ods read |
| `all_sheets` | `bool`, False | xlsx/xls/ods read |
| `header` | `bool`, True; False → columns `column_1..n` on read, no header row on write | all |
| `table` | `str \| None`, None: the only table on read (several → InvalidInput listing them), `data` on write | sqlite |

Options that do not apply to the pair are ignored (only `delimiter` on a non-csv target is
rejected with `only_for`, as other converters do).

Rules:

- **JSON**: parsed with `json.loads`; top level must be a list of objects, else InvalidInput
  ("JSON must be a list of records; nested JSON is not tabular"). JSON Lines: every line an
  object. Nested values (dict/list) in any flat output are written as compact JSON text.
- **all_sheets**: target xlsx/ods → one workbook with every sheet; other targets → one file
  per sheet, `<sheet>.<target>`, names made safe (`/\:*?"<>|` → `_`, trimmed, deduped with
  `-2`), zipped by the engine. A missing `sheet` → InvalidOptions naming the sheets.
- **SQLite read**: `sqlite3.connect("file:...?mode=ro&immutable=1", uri=True)`,
  `setconfig(SQLITE_DBCONFIG_DEFENSIVE, True)`, `SQLITE_DBCONFIG_TRUSTED_SCHEMA` off, tables
  from `sqlite_master where type='table' and name not like 'sqlite_%'` only; the name is
  quoted. SQLite write: new file, `to_sql(table, index=False)`.
- **Cell limit**: new `CoreSettings.max_table_cells` (`CONVERTLY_MAX_TABLE_CELLS`, default
  50 000 000) → InputTooLarge. Checked from metadata before reading for parquet
  (`pq.ParquetFile.metadata`), feather (`pa.ipc` schema + row count) and sqlite
  (`count(*)` × columns); after reading for the rest.
- **Write limits**: XLSX over 1 048 576 rows or 16 384 columns → InvalidInput naming the limit.
  Datetimes with time zones are made naive (UTC) for Excel/ODS. Markdown via
  `DataFrame.to_markdown(index=False)`; HTML via `to_html(index=False)`; XML via
  `to_xml(index=False, parser="lxml")` with column names made valid XML names.
- **HTML read**: the first `<table>`; none → InvalidInput.
- Library errors on read (`ParserError`, `ValueError`, `ArrowInvalid`, `CalamineError`,
  `XMLSyntaxError`, `sqlite3.DatabaseError`) → InvalidInput("Cannot read <name> as <format>").

### Elsewhere

- `core/pyproject.toml`: extra `data`, `all = [image,pdf,data]`; `xlwt` in the workspace dev
  group. `.env.example`: `CONVERTLY_MAX_TABLE_CELLS`.
- Docs regenerate (`make formats-docs`, `make api-types`: the catalog changes). Worker
  Dockerfile: nothing (no system tools). Frontend: nothing (options come from the schema).
- `src/backend/AGENTS.md`: mention the `data` family and `legacy_encodings` on csv/tsv.

## Left to the builder

Exact error wording, the column-name cleanup for XML, ODS writer details (date style, column
width none), where `delimiter` sniffing falls back (`csv.Sniffer` failing → `,`).
