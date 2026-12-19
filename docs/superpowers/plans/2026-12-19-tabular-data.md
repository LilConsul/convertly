# Tabular data conversion Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Approved | 2026-12-19 | 2026-12-19 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One `data` converter that converts tables between CSV, TSV, JSON, JSON Lines, XLSX, XLS (read), ODS, Parquet, Feather, HTML, Markdown (write), XML and SQLite.

**Architecture:** Read any source into `dict[str, DataFrame]` (sheet → frame), check the cell limit, write the target. Calamine reads spreadsheets, openpyxl writes XLSX, our own lxml writer writes ODS.

**Tech Stack:** pandas 3.1.2, python-calamine 0.11.0, openpyxl 3.1.5, pyarrow 26.0.1, tabulate 0.10.0, lxml 6.2.1; xlwt (dev, fixtures).

**Spec:** `docs/superpowers/specs/2026-12-19-tabular-data-design.md`

## Global Constraints

- Start from `master` after PR #170 merges (or from its branch `denys/feat/be/structured-data`): it adds the `xml` format and the `structured` converter this plan relies on.

- All paths below are under `src/backend/core/` unless they start with `docs/`, `.env` or `src/`.
- Run tests from `src/backend`: `uv run pytest core/tests/<path> -q`. Use `uv`, never bare `python`.
- Converter libraries are imported inside functions, never at module top (tab completion imports formats).
- Every converter error is a `ConvertlyError` subclass (`InvalidInputError`, `InvalidOptionsError`, `InputTooLargeError`).
- XML only with `parser="lxml"`; HTML only with `flavor="lxml"`.
- Default `CONVERTLY_MAX_TABLE_CELLS` = 50 000 000. Default SQLite write table = `data`.
- Fixtures are generated in `tmp_path` inside tests; no binary files committed.
- Commits: `feat(be): ...`, LF endings.

## Review Focus

- CSV with a UTF-8 BOM and `encoding=cp1251` given: the BOM wins, the header has no `\ufeff` (Task 5).
- Sheet names with `/` or duplicates after cleanup in `all_sheets` zips: safe, unique file names (Task 7).
- SQLite file whose only "table" is a view, or with triggers: InvalidInput "no tables", nothing executed (Task 5).
- Empty table (header only) to every target: a valid non-empty file, not "produced no output" (Task 7).
- Column names that are not valid XML names (`1st col`, `a b`) to XML: the file is written and reads back (Task 6).

---

### Task 1: Dependencies and the cell-limit setting

**Files:**
- Modify: `pyproject.toml`, `src/backend/pyproject.toml` (dev group), `convertly_core/core_settings.py`, `.env.example`
- Test: `tests/test_settings.py`

**Interfaces:**
- Produces: `core_settings.max_table_cells: int` (`Field(default=50_000_000, gt=0)`), extra `data`.

- [ ] **Step 1:** Test `test_max_table_cells_default_and_env`: default is `50_000_000`; with `CONVERTLY_MAX_TABLE_CELLS=10` via `monkeypatch` and `use_core_settings`, it is `10`.
- [ ] **Step 2:** Run it, expect FAIL (no attribute).
- [ ] **Step 3:** Add the field (with its line in the class docstring). `uv add --package convertly-core --optional data pandas==3.1.2 openpyxl==3.1.5 python-calamine==0.11.0 pyarrow==26.0.1 tabulate==0.10.0 lxml==6.2.1`; set `all = ["convertly-core[image,pdf,structured,data]"]`; add `xlwt` to the workspace `dev` group; add `CONVERTLY_MAX_TABLE_CELLS=50000000` with a comment to `.env.example`.
- [ ] **Step 4:** `uv sync --all-extras` and run the test, expect PASS; `uv run pytest core/tests/test_package.py -q` PASS.
- [ ] **Step 5:** Commit `build(be): add the data extra and the table cell limit`.

### Task 2: Text formats and encoding-free CSV detection

**Files:**
- Modify: `convertly_core/formats/base.py`, `convertly_core/formats/text.py`, `convertly_core/formats/detection.py`
- Test: `tests/formats/test_tabular_text.py`

**Interfaces:**
- Produces: formats `tsv` (`.tsv`, `.tab`, mime `text/tab-separated-values`), `jsonl` (`.jsonl`, `.ndjson`, alias `ndjson`, label `JSON Lines`, mime `application/x-ndjson`) (`xml` already exists from #170: do not add it); `TextFormat.any_encoding: ClassVar[bool] = False`, True on `Csv` and `Tsv`.

- [ ] **Step 1:** Tests:
  - `test_cp1251_csv_detected`: file `a.csv` with `"имя;n\nЁжик;1\n".encode("cp1251")` → `detect_format == "csv"`.
  - `test_jsonl_detected` (`{"a":1}\n{"a":2}\n` → `jsonl`) and `test_jsonl_rejects_non_object_line` (`[1]\n` → `InvalidInputError`).
  - `test_tsv_name`: `normalize_format("TSV") == "tsv"`, `normalize_format("ndjson") == "jsonl"`.
- [ ] **Step 2:** Run, expect FAIL.
- [ ] **Step 3:** In `detect_format`, after picking `text_fmt`: `if text_fmt.any_encoding: return text_fmt.name` (before decoding). `Jsonl.check_text`: every non-blank line `json.loads` to a `dict`, else `ValueError`.
- [ ] **Step 4:** Run the new tests and `core/tests/formats`, expect PASS.
- [ ] **Step 5:** Commit `feat(be): add tsv and jsonl formats`.

### Task 3: Binary formats: ODS, XLS (OLE2), Parquet, Feather, SQLite

**Files:**
- Create: `convertly_core/formats/ole.py`, `convertly_core/formats/data.py`
- Modify: `convertly_core/formats/document.py`, `convertly_core/formats/__init__.py`
- Test: `tests/formats/test_tabular_binary.py`

**Interfaces:**
- Produces: `ole.stream_names(path: Path) -> list[str] | None` (None when not a valid OLE2 file); formats `ods`, `xls` (in `document`), family `DataFormat` (`family="data"`, label `Data`) with `parquet` (magic `PAR1`), `feather` (magic `ARROW1`, alias `arrow`, extensions `.feather`, `.arrow`, `.ipc`, label `Feather`), `sqlite` (magic `SQLite format 3\x00`, extensions `.sqlite`, `.sqlite3`, `.db`, label `SQLite`).

- [ ] **Step 1:** Tests, fixtures made with pandas/xlwt/sqlite3 in `tmp_path` (`pytest.importorskip("pandas")`):
  - `test_detects_<fmt>` for ods, xls, parquet, feather, sqlite, each with a wrong extension `.bin`.
  - `test_ole_without_workbook_is_not_xls`: a file with OLE magic + garbage → not `xls` (raises `InvalidInputError` "Cannot tell").
  - `test_stream_names_xls`: `"Workbook" in stream_names(path)` for an xlwt file.
- [ ] **Step 2:** Run, expect FAIL.
- [ ] **Step 3:** `ole.stream_names`: parse the 512-byte header (sector shift at 0x1E, first directory sector at 0x30, DIFAT array at 0x4C for the first 109 FAT sectors), follow the directory chain through the FAT, decode each 128-byte entry name (UTF-16LE, length at offset 0x40). Stop after 4 MiB read or a repeated sector; any `struct.error`/`IndexError`/`OSError` → None. `Xls.sniff`: magic `D0CF11E0A1B11AE1` and `{"Workbook", "Book"} & set(names)`. `Ods(ZipFormat)` same as `Odt` with its own mime `application/vnd.oasis.opendocument.spreadsheet`. Register `data` in `formats/__init__.py` and export `DataFormat`.
- [ ] **Step 4:** Run, expect PASS; also `uv run pytest core/tests -q -k "format or catalog"`.
- [ ] **Step 5:** Commit `feat(be): detect ods, xls, parquet, feather and sqlite`.

### Task 4: ODS writer

**Files:**
- Create: `convertly_core/converters/data/__init__.py` (empty for now), `convertly_core/converters/data/ods.py`
- Test: `tests/converters/data/test_ods.py`

**Interfaces:**
- Produces: `write_ods(sheets: Mapping[str, DataFrame], path: Path, *, header: bool) -> None`.

- [ ] **Step 1:** Tests: `test_ods_round_trip` writes `{"One": df, "Two": df2}` (str, int, float, bool, datetime, NaN columns) and reads back with `pd.read_excel(path, sheet_name=None, engine="calamine")`: same sheet names, column names, values (NaN → empty); `test_ods_is_detected` (`detect_format == "ods"`); `test_ods_speed` writes 200 000 cells in under 5 s.
- [ ] **Step 2:** Run, expect FAIL.
- [ ] **Step 3:** Zip with `mimetype` first and `ZIP_STORED`, then `META-INF/manifest.xml` and `content.xml` deflated. `content.xml` streamed with `lxml.etree.xmlfile`: one `table:table table:name=...` per sheet, rows of `table:table-cell` with `office:value-type` float (`office:value`), boolean (`office:boolean-value`), date (`office:date-value` ISO), string (`text:p`); NaN/None → empty cell. Namespaces `office`, `table`, `text` of ODF 1.2, `office:version="1.2"`.
- [ ] **Step 4:** Run, expect PASS.
- [ ] **Step 5:** Commit `feat(be): add a streaming ods writer`.

### Task 5: Readers

**Files:**
- Create: `convertly_core/converters/data/readers.py`, `convertly_core/converters/data/sqlite.py`
- Test: `tests/converters/data/test_readers.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True, slots=True) class ReadOptions: delimiter: str | None; encoding: str; sheet: str | None; all_sheets: bool; header: bool; table: str | None`
  - `read_table(src: Path, source: str, opts: ReadOptions) -> dict[str, DataFrame]` (single-table formats key `"data"`; spreadsheets key = sheet name).
  - `check_cells(count: int) -> None` raising `InputTooLargeError` above `core_settings.max_table_cells`.
  - `sqlite.open_readonly(path: Path) -> sqlite3.Connection`, `sqlite.table_names(conn) -> list[str]`.

- [ ] **Step 1:** Tests:
  - `test_cp1251_csv` (acceptance): `encoding="cp1251"`, delimiter None → columns `["имя", "n"]`, value `Ёжик`.
  - `test_bom_wins_over_encoding`: UTF-8 BOM file, `encoding="cp1251"` → first column `имя` without `\ufeff`.
  - `test_unknown_encoding` → `InvalidOptionsError`.
  - `test_header_false`: columns `column_1`, `column_2`, first row kept as data.
  - `test_json_not_records` for `{"a": {"b": 1}}` and `[1, 2]` → `InvalidInputError` with "list of records".
  - `test_sheet_by_name_index_missing`: `sheet="Two"`, `sheet="1"` pick the second sheet; `sheet="Nope"` → `InvalidOptionsError` whose message lists `One, Two`.
  - `test_all_sheets` returns both sheets in order.
  - `test_xls_read` (xlwt fixture).
  - `test_sqlite_view_only` → `InvalidInputError` "no tables"; `test_sqlite_several_tables_needs_table` → `InvalidInputError` listing names; `test_sqlite_table_option`.
  - `test_cell_limit_parquet_before_read`: `max_table_cells=5`, 3×2 parquet → `InputTooLargeError`, with `pandas.read_parquet` monkeypatched to fail if called.
  - `test_xml_xxe_blocked`: entity to a file in `tmp_path` → `InvalidInputError` or the secret text absent.
  - `test_html_no_table` → `InvalidInputError`.
- [ ] **Step 2:** Run, expect FAIL.
- [ ] **Step 3:** One private reader per source, chosen by a `dict[str, Callable]`. CSV/TSV: encoding from `text_encoding(head)` when it is not `utf-8-sig`-without-BOM, else `opts.encoding` (codec checked with `codecs.lookup`); delimiter None → `csv.Sniffer().sniff(sample, ",;\t|")` falling back to `,` (csv) or tab (tsv). JSON/JSONL: `json.loads` then `pd.DataFrame.from_records`, rejecting non-list/non-dict items. Spreadsheets: `pd.read_excel(engine="calamine", sheet_name=None if all_sheets else ..., header=0 if header else None)`. Parquet/Feather: row count × columns from `pyarrow.parquet.ParquetFile(src).metadata` / `pyarrow.ipc.open_file(src)` then `check_cells` before `read_parquet`/`read_feather`. SQLite: `open_readonly` uses `sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)`, `setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)`, `setconfig(sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA, False)`; tables from `sqlite_master` (`type='table'`, not `sqlite_%`); `count(*)` check, then `read_sql_query` with the name double-quoted. XML `read_xml(parser="lxml")`, HTML `read_html(flavor="lxml")[0]`. `header=False` renames to `column_1..n`. After reading, `check_cells(df.size)` per sheet. Map library errors (spec list) to `InvalidInputError(f"Cannot read {src.name} as {source}")`.
- [ ] **Step 4:** Run, expect PASS.
- [ ] **Step 5:** Commit `feat(be): read tabular formats into dataframes`.

### Task 6: Writers

**Files:**
- Create: `convertly_core/converters/data/writers.py`
- Test: `tests/converters/data/test_writers.py`

**Interfaces:**
- Consumes: `write_ods` (Task 4).
- Produces: `@dataclass(frozen=True, slots=True) class WriteOptions: delimiter: str | None; header: bool; table: str` and `write_table(sheets: Mapping[str, DataFrame], target: str, out: Path, opts: WriteOptions) -> None` (xlsx/ods write every sheet; other targets get exactly one frame, a `ValueError` otherwise).

- [ ] **Step 1:** Tests: `test_write_<target>` for every target (csv tsv json jsonl xlsx ods parquet feather html md xml sqlite), each read back (md: contains `| name`) with same columns and values; `test_nested_values_as_json_text` (cell `{"b": 1}` → csv text `{"b":1}`); `test_xlsx_row_limit` (monkeypatch the limit constant to 2, 3 rows → `InvalidInputError` naming the limit); `test_tz_aware_to_xlsx` writes; `test_xml_bad_column_names` (`"1st col"`, `"a b"`) writes and reads back 2 columns; `test_empty_frame_<target>` gives a non-empty file.
- [ ] **Step 2:** Run, expect FAIL.
- [ ] **Step 3:** Before writing: dict/list cells → `json.dumps(v, separators=(",", ":"), ensure_ascii=False)`; tz-aware datetimes → UTC naive for xlsx/ods. CSV/TSV `to_csv(index=False, sep=..., header=opts.header)`, UTF-8 without BOM. JSON `to_json(orient="records", date_format="iso", force_ascii=False)`, JSONL with `lines=True`. XLSX `pd.ExcelWriter(engine="openpyxl")`, sheet names cut to 31 chars; limits `XLSX_MAX_ROWS = 1_048_576`, `XLSX_MAX_COLS = 16_384`. Parquet/Feather `index=False` / `reset_index(drop=True)`, column names as `str`. HTML `to_html(index=False)`, MD `to_markdown(index=False)`, XML `to_xml(index=False, parser="lxml")` after renaming columns to valid names (`[^A-Za-z0-9_.-]` → `_`, leading non-letter gets `c_`, deduped). SQLite: new file, `to_sql(opts.table, index=False)`.
- [ ] **Step 4:** Run, expect PASS.
- [ ] **Step 5:** Commit `feat(be): write dataframes to tabular formats`.

### Task 7: The `data` converter

**Files:**
- Create: `convertly_core/converters/data/base.py`
- Modify: `convertly_core/converters/data/__init__.py`, `convertly_core/converters/__init__.py`, `convertly_core/framework/requirements.py` (shared `Module` constants)
- Test: `tests/converters/data/test_converter.py`

**Interfaces:**
- Consumes: `read_table`, `ReadOptions`, `write_table`, `WriteOptions`.
- Produces: registered converter `DataConverter`, `name = "data"`, `label = "Tabular data"`, `queue = "fast"`, sources `{csv, tsv, json, jsonl, xlsx, xls, ods, parquet, feather, html, xml, sqlite}`, targets the same minus `xls` plus `md`, `skip_pairs = frozenset({("json", "xml"), ("xml", "json")})` plus every `(f, f)` (new `Converter` ClassVar `skip_pairs: ClassVar[frozenset[tuple[str, str]]] = frozenset()`; `register` leaves those pairs out). Source format: `_source: str = PrivateAttr()` set in `model_post_init(context)` from `context["source"]`, as `structured` does in #170.
- Options (fields with attribute docstrings, spec table): `delimiter: str | None = Field(None, json_schema_extra=only_for("csv", "tsv"))` (one character), `encoding: str = "utf-8"`, `sheet: str | None = None`, `all_sheets: bool = False`, `header: bool = True`, `table: str | None = None`.

- [ ] **Step 1:** Tests through `convertly_core.convert(...)`:
  - `test_round_trip_csv_xlsx_parquet_csv` (acceptance): values and column names equal to the start.
  - `test_all_sheets_to_csv_zips` (acceptance): 2-sheet xlsx → result `.zip` with `One.csv`, `Two.csv`.
  - `test_all_sheets_xlsx_to_ods_one_workbook`: output `.ods` with sheets `One`, `Two`.
  - `test_sheet_names_made_safe`: sheets `a/b` and `a:b` → zip members `a_b.csv`, `a_b-2.csv`.
  - `test_cp1251_csv_to_json` via `convert(..., {"encoding": "cp1251"})`.
  - `test_delimiter_rejected_for_xlsx_target` → `InvalidOptionsError`.
  - `test_catalog_lists_pairs`: `registry.find("csv", "md").name == "data"` and `registry.find("xls", "csv")`; `find("csv", "xls")` raises `UnsupportedConversionError`.
- [ ] **Step 2:** Run, expect FAIL.
- [ ] **Step 3:** Requirements `PANDAS = Module("pandas", extra="data")`, `CALAMINE = Module("python_calamine", extra="data", package="python-calamine")`, `OPENPYXL`, `PYARROW`, `TABULATE`, `LXML` (all `extra="data"`) in `requirements.py`; `requires` lists all six (one converter, one extra). `_convert`: progress `0.1 "read"`, `read_table`, progress `0.6 "write"`; spreadsheet target or one frame → `work_dir / f"out.{target}"`; several frames to a flat target → one file per sheet with the safe, deduped name (`[/\\:*?"<>|]` → `_`, strip, empty → `sheet`, `-2`, `-3` suffixes). Add `skip_pairs` to `framework/converter.py` and subtract it from `pairs` in `framework/registry.register`. Tests: `test_skipped_pairs`: `find("csv", "csv")` raises `UnsupportedConversionError`, `find("json", "xml").name == "structured"`, `find("csv", "xml").name == "data"`, `webp→webp` stays registered; `test_source_from_context`: a TSV stored without extension, `convert(..., source_format="tsv")` reads tab-separated.
- [ ] **Step 4:** Run, expect PASS; run `uv run pytest core/tests -q`.
- [ ] **Step 5:** Commit `feat(be): convert tabular data with pandas`.

### Task 8: Docs, generated files, checks

**Files:**
- Modify: `src/backend/AGENTS.md`, generated `docs/formats.md`, `src/backend/cli/README.md` (formats table), `docs/openapi.json`, `src/frontend/src/lib/api/schema.d.ts` if they change
- Test: `make check`

- [ ] **Step 1:** In `src/backend/AGENTS.md`, mention the `data` family (`formats/data.py`), `TextFormat.any_encoding`, `formats/ole.py`, and `converters/data/`.
- [ ] **Step 2:** `make formats-docs` and `make api-types`.
- [ ] **Step 3:** `make check`, expect all green (lint, typecheck, tests, docs-check). Fix and rerun until green.
- [ ] **Step 4:** Check `uv run convertly formats csv` lists the `data` targets.
- [ ] **Step 5:** Commit `docs(be): document tabular data conversion`; PR title `feat(be): convert tabular data (csv, excel, ods, parquet, ...)`, body `Closes #29`.
