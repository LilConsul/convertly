"""Writing pandas DataFrames to a table file."""

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING

from convertly_core.converters.data.ods import INVALID_XML, write_ods
from convertly_core.errors import ErrorDetail, InvalidInputError, InvalidOptionsError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from pathlib import Path

    from pandas import DataFrame, Series

    type Writer = Callable[[DataFrame, Path, WriteOptions], None]
    type SheetsWriter = Callable[[Mapping[str, DataFrame], Path, WriteOptions], None]

XLSX_MAX_ROWS = 1_048_576
XLSX_MAX_COLS = 16_384
_XLSX_NAME_LENGTH = 31

# What Excel refuses in a sheet name, plus what XML cannot hold (the ODS writer refuses it too)
_UNSAFE_SHEET_NAME = re.compile(r"[\[\]*?:/\\\x00-\x1f\ud800-\udfff\ufffe\uffff]")
# XML 1.0 names (fifth edition), without the colon: what may start one, and what else may follow
_NAME_START = (
    "A-Za-z\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u02ff\u0370-\u037d\u037f-\u1fff\u200c-\u200d"
    "\u2070-\u218f\u2c00-\u2fef\u3001-\ud7ff\uf900-\ufdcf\ufdf0-\ufffd\U00010000-\U000effff"
)
_NOT_NAME_CHAR = re.compile(rf"[^{_NAME_START}0-9_.\-\u00b7\u0300-\u036f\u203f-\u2040]")
_NAME_START_CHAR = re.compile(rf"[{_NAME_START}]")  # not `_`, which gets a letter before it
_LINE_BREAK = re.compile(r"\r\n|\r|\n")
_XML_TARGETS = frozenset({"xlsx", "ods", "xml"})  # XML 1.0 inside: no control characters
_ARROW_TARGETS = frozenset({"parquet", "feather"})  # one type per column


@dataclass(frozen=True, slots=True)
class WriteOptions:
    """What the writer needs from the converter's options."""

    delimiter: str | None
    header: bool
    table: str


def write_table(
    sheets: Mapping[str, DataFrame], target: str, out: Path, opts: WriteOptions
) -> None:
    """Write `sheets` to `out` as a file of the format `target`.

    A spreadsheet (`xlsx`, `ods`) gets one sheet per frame, named after it. Any other format holds
    one table. Missing values (`None`, `NaN`, `NaT`, `pandas.NA`) are an empty cell, or `null` in
    JSON. A dict or a list in a cell is written as compact JSON text, except in JSON itself. With
    `opts.header` false, the first row of a csv, tsv, xlsx or ods file is data; the other formats
    always name their columns.

    Raises:
        ValueError: `sheets` has several frames and `target` is no spreadsheet.
        InvalidInputError: A sheet is over the limits of an XLSX file, or a sqlite table has no
            columns.
        InvalidOptionsError: The delimiter is not one character that a csv file can use, or the
            sqlite table name is empty.
    """
    if target in _SPREADSHEET_WRITERS:
        frames = {name: _prepare(frame, target) for name, frame in sheets.items()}
        _SPREADSHEET_WRITERS[target](frames, out, opts)
        return
    if len(sheets) != 1:
        raise ValueError(f"A {target} file holds one table, not {len(sheets)}")
    (frame,) = sheets.values()
    _WRITERS[target](_prepare(frame, target), out, opts)


def _prepare(frame: DataFrame, target: str) -> DataFrame:
    """A copy with text column names, flat cells and, for a spreadsheet, naive UTC datetimes."""
    import pandas as pd
    from pandas.api.types import is_object_dtype

    frame = frame.set_axis([str(name) for name in frame.columns], axis=1)
    for position, dtype in enumerate(frame.dtypes):
        column = frame.iloc[:, position]
        if target in _SPREADSHEET_WRITERS and isinstance(dtype, pd.DatetimeTZDtype):
            frame.isetitem(position, column.dt.tz_convert("UTC").dt.tz_localize(None))
        elif target not in {"json", "jsonl"} and is_object_dtype(dtype) and _has_nested(column):
            frame.isetitem(position, column.map(_nested_text))
        if target in _ARROW_TARGETS and is_object_dtype(frame.dtypes.iloc[position]):
            frame.isetitem(position, _one_type(frame.iloc[:, position]))
    if target in _XML_TARGETS:
        _check_xml_text(frame, target)
    return frame


def _one_type(column: Series) -> Series:
    """`column` as is when its values share one type, else as text (missing values stay missing).

    Arrow takes one type per column, and JSON or HTML often mix numbers and text in one.
    """
    import pandas as pd

    present = column[column.notna()]
    if len({type(value) for value in present}) <= 1:
        return column
    return column.map(lambda value: None if pd.isna(value) else str(value))


def _check_xml_text(frame: DataFrame, target: str) -> None:
    """Refuse a column name or a text cell with a control character, which XML cannot hold.

    Raises:
        InvalidInputError: One has such a character.
    """
    from pandas.api.types import is_object_dtype, is_string_dtype

    texts = [name for name in frame.columns if INVALID_XML.search(name)]
    for position, (name, dtype) in enumerate(zip(frame.columns, frame.dtypes, strict=True)):
        if texts:
            break
        if is_object_dtype(dtype) or is_string_dtype(dtype):
            column = frame.iloc[:, position]
            if any(isinstance(v, str) and INVALID_XML.search(v) for v in column):
                texts.append(name)
    if texts:
        raise InvalidInputError(
            f"The column {texts[0]!r} has a control character, which {target.upper()} cannot hold"
        )


def _has_nested(column: object) -> bool:
    import numpy as np

    return any(isinstance(value, dict | list | np.ndarray) for value in column)  # ty: ignore[not-iterable]


def _nested_text(value: object) -> object:
    import numpy as np

    if isinstance(value, np.ndarray):  # what parquet and feather give for a list
        value = value.tolist()
    if isinstance(value, dict | list):
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str)
    return value


def _write_delimited(frame: DataFrame, out: Path, opts: WriteOptions, default: str) -> None:
    delimiter = default if opts.delimiter is None else opts.delimiter
    if len(delimiter) != 1 or delimiter in '"\r\n':
        message = f"The delimiter {delimiter!r} must be one character, and no quote or line break"
        raise InvalidOptionsError(
            message, errors=[ErrorDetail(loc=("delimiter",), msg=message, type="value_error")]
        )
    frame.to_csv(
        out, index=False, sep=delimiter, header=opts.header, encoding="utf-8", lineterminator="\n"
    )


def _write_csv(frame: DataFrame, out: Path, opts: WriteOptions) -> None:
    _write_delimited(frame, out, opts, ",")


def _write_tsv(frame: DataFrame, out: Path, opts: WriteOptions) -> None:
    _write_delimited(frame, out, opts, "\t")


def _write_json(frame: DataFrame, out: Path, _opts: WriteOptions) -> None:
    frame.to_json(out, orient="records", date_format="iso", force_ascii=False)


def _write_jsonl(frame: DataFrame, out: Path, _opts: WriteOptions) -> None:
    if frame.empty:  # no records, but a file with nothing in it counts as no output
        out.write_bytes(b"\n")
        return
    frame.to_json(out, orient="records", lines=True, date_format="iso", force_ascii=False)


def _sheet_names(names: Iterable[str], limit: int | None) -> list[str]:
    """Names a spreadsheet takes.

    No square brackets, `*?:/` and backslash, or control characters; no apostrophe at either end;
    `Sheet` for none; at most `limit` characters; unique when case is ignored.
    """
    used: set[str] = set()
    result: list[str] = []
    for name in names:
        base = _UNSAFE_SHEET_NAME.sub("", name)[:limit].strip("'") or "Sheet"
        candidate = base
        number = 1
        while candidate.lower() in used:
            number += 1
            suffix = f"-{number}"
            candidate = base[: len(base) if limit is None else limit - len(suffix)] + suffix
        used.add(candidate.lower())
        result.append(candidate)
    return result


def _check_xlsx_limits(name: str, frame: DataFrame, opts: WriteOptions) -> None:
    rows = len(frame) + opts.header
    if rows > XLSX_MAX_ROWS:
        raise InvalidInputError(
            f"The sheet {name!r} has {rows:,} rows; an XLSX file holds at most {XLSX_MAX_ROWS:,}"
        )
    if len(frame.columns) > XLSX_MAX_COLS:
        raise InvalidInputError(
            f"The sheet {name!r} has {len(frame.columns):,} columns; "
            f"an XLSX file holds at most {XLSX_MAX_COLS:,}"
        )


def _write_xlsx(sheets: Mapping[str, DataFrame], out: Path, opts: WriteOptions) -> None:
    import pandas as pd

    for name, frame in sheets.items():
        _check_xlsx_limits(name, frame, opts)
    names = _sheet_names(sheets, _XLSX_NAME_LENGTH)
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        for name, frame in zip(names, sheets.values(), strict=True):
            frame.to_excel(writer, sheet_name=name, index=False, header=opts.header)
            sheet = writer.sheets[name]
            for row, column in _formula_like(frame, header=opts.header):
                sheet.cell(row=row, column=column).data_type = "s"  # openpyxl made it a formula


def _formula_like(frame: DataFrame, *, header: bool) -> list[tuple[int, int]]:
    """Where a sheet written from `frame` has text that openpyxl takes for a formula.

    That is text that starts with `=`. Gives the (row, column) of each cell, counted from 1. Only
    text columns are looked at.
    """
    import numpy as np
    from pandas.api.types import is_object_dtype, is_string_dtype

    found = [
        (1, number) for number, name in enumerate(frame.columns, 1) if header and name[:1] == "="
    ]
    first_row = 2 if header else 1
    for number, dtype in enumerate(frame.dtypes, 1):
        column = frame.iloc[:, number - 1]
        if is_object_dtype(dtype):
            matches = column.map(lambda value: isinstance(value, str) and value.startswith("="))
        elif is_string_dtype(dtype):
            matches = column.str.startswith("=")
        else:
            continue
        rows = np.flatnonzero(matches.fillna(value=False).to_numpy(dtype=bool))
        found += [(first_row + int(row), number) for row in rows]
    return found


def _write_ods(sheets: Mapping[str, DataFrame], out: Path, opts: WriteOptions) -> None:
    named = dict(zip(_sheet_names(sheets, None), sheets.values(), strict=True))
    write_ods(named, out, header=opts.header)


def _write_parquet(frame: DataFrame, out: Path, _opts: WriteOptions) -> None:
    frame.to_parquet(out, index=False, engine="pyarrow")


def _write_feather(frame: DataFrame, out: Path, _opts: WriteOptions) -> None:
    frame.reset_index(drop=True).to_feather(out)


def _write_html(frame: DataFrame, out: Path, _opts: WriteOptions) -> None:
    import numpy as np
    from pandas.api.types import is_extension_array_dtype

    for position, dtype in enumerate(frame.dtypes):
        column = frame.iloc[:, position]
        if is_extension_array_dtype(dtype) and column.isna().any():
            # `na_rep` does not reach pandas' NA, which would be written as the text `<NA>`
            frame.isetitem(position, column.astype(object).where(column.notna(), np.nan))
    table = frame.to_html(index=False, na_rep="")
    # A page, so that a reader that does not guess takes the table's text as UTF-8
    html = f'<!DOCTYPE html>\n<html>\n<head>\n<meta charset="utf-8">\n</head>\n<body>\n{table}\n</body>\n</html>\n'
    out.write_text(html, encoding="utf-8", newline="\n")


def _md_text(value: object) -> object:
    """A text safe in a table cell: backslash and `|` escaped, a line break shown as `<br>`."""
    if not isinstance(value, str):
        return value
    return _LINE_BREAK.sub("<br>", value).replace("\\", "\\\\").replace("|", "\\|")


def _write_md(frame: DataFrame, out: Path, _opts: WriteOptions) -> None:
    # tabulate shows pandas' NA as `<NA>` and NaN as `nan`; only None is an empty cell
    shown = frame.astype(object).map(_md_text).astype(object).where(frame.notna(), None)
    shown = shown.set_axis([_md_text(name) for name in shown.columns], axis=1)
    # and it would reformat a text that looks like a number ("007", "1e3")
    markdown = shown.to_markdown(index=False, disable_numparse=True)
    out.write_text(markdown + "\n", encoding="utf-8", newline="\n")


def _xml_names(names: Iterable[str]) -> list[str]:
    """Valid, unique XML element names: what XML 1.0 allows, starting with a letter."""
    used: set[str] = set()
    result: list[str] = []
    for name in names:
        base = _NOT_NAME_CHAR.sub("_", name)
        if not _NAME_START_CHAR.match(base):
            base = f"c_{base}"
        candidate = base
        number = 1
        while candidate in used:
            number += 1
            candidate = f"{base}_{number}"
        used.add(candidate)
        result.append(candidate)
    return result


def _write_xml(frame: DataFrame, out: Path, _opts: WriteOptions) -> None:
    frame.set_axis(_xml_names(frame.columns), axis=1).to_xml(out, index=False, parser="lxml")


def _write_sqlite(frame: DataFrame, out: Path, opts: WriteOptions) -> None:
    if not opts.table.strip():
        message = "The table name must not be empty"
        raise InvalidOptionsError(
            message, errors=[ErrorDetail(loc=("table",), msg=message, type="value_error")]
        )
    if frame.columns.empty:
        raise InvalidInputError("The table has no columns, so a database table cannot be made")
    # SQLite column names are equal when only their case differs
    frame = frame.set_axis(_unique_ignoring_case(frame.columns), axis=1)
    with closing(sqlite3.connect(out)) as conn:
        frame.to_sql(opts.table, conn, index=False)


def _unique_ignoring_case(names: Iterable[str]) -> list[str]:
    """`names` with `_2`, `_3`, ... added to a repeat, comparing them case-insensitively."""
    used: set[str] = set()
    result: list[str] = []
    for name in names:
        candidate = name
        number = 1
        while candidate.casefold() in used:
            number += 1
            candidate = f"{name}_{number}"
        used.add(candidate.casefold())
        result.append(candidate)
    return result


_WRITERS: dict[str, Writer] = {
    "csv": _write_csv,
    "tsv": _write_tsv,
    "json": _write_json,
    "jsonl": _write_jsonl,
    "parquet": _write_parquet,
    "feather": _write_feather,
    "html": _write_html,
    "md": _write_md,
    "xml": _write_xml,
    "sqlite": _write_sqlite,
}
_SPREADSHEET_WRITERS: dict[str, SheetsWriter] = {"xlsx": _write_xlsx, "ods": _write_ods}
