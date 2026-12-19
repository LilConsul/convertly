"""Tabular data between CSV, TSV, JSON, Excel, ODS, Parquet and more.

Every file is read into pandas DataFrames, one per sheet, and written out from them.
"""

import re
from typing import TYPE_CHECKING, Annotated, Any, override

from pydantic import Field, PrivateAttr

from convertly_core.converters.data.readers import ReadOptions, read_table
from convertly_core.converters.data.writers import WriteOptions, write_table
from convertly_core.formats import detect_format
from convertly_core.framework import Converter, register
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.options import only_for
from convertly_core.framework.requirements import (
    CALAMINE,
    LXML,
    OPENPYXL,
    PANDAS,
    PYARROW,
    TABULATE,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from pandas import DataFrame

_SOURCES = frozenset(
    {
        "csv",
        "tsv",
        "json",
        "jsonl",
        "xlsx",
        "xls",
        "ods",
        "parquet",
        "feather",
        "html",
        "xml",
        "sqlite",
    }
)
_TARGETS = (_SOURCES - {"xls"}) | {"md"}
# A file of the same format is no conversion, and `structured` owns json <-> xml.
_SKIPPED = frozenset({("json", "xml"), ("xml", "json")}) | {(f, f) for f in _SOURCES & _TARGETS}
_WORKBOOKS = frozenset({"xlsx", "ods"})  # hold every sheet in one file

_UNSAFE_FILE_NAME = re.compile(r'[/\\:*?"<>|]')
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f]")
_FILE_NAME_LENGTH = 100  # leaves room for the extension, and for the path, on any system


def _file_names(names: Iterable[str]) -> list[str]:
    """One file name stem for each sheet: safe on any system, at most 100 characters and unique.

    A suffix for a repeat is within the 100, and equal names are told apart whatever the case.
    """
    used: set[str] = set()
    result: list[str] = []
    for name in names:
        safe = _CONTROL_CHARACTERS.sub("", _UNSAFE_FILE_NAME.sub("_", name))
        base = safe[:_FILE_NAME_LENGTH].strip() or "sheet"
        candidate = base
        number = 1
        while candidate.lower() in used:
            number += 1
            suffix = f"-{number}"
            candidate = base[: _FILE_NAME_LENGTH - len(suffix)] + suffix
        used.add(candidate.lower())
        result.append(candidate)
    return result


@register
class DataConverter(Converter):
    """Convert tables between CSV, TSV, JSON, JSON Lines, Excel, ODS, Parquet, Feather, HTML, XML, SQLite and Markdown.

    Only values are kept: no formulas, styles or merged cells. A spreadsheet has several sheets:
    the first is read, or the one named by `sheet`, or all with `all_sheets`. Every sheet
    becomes a sheet of an XLSX or ODS result, and a file of its own in a zip for any other target.
    Markdown is written only.
    """

    name = "data"
    label = "Tabular data"
    sources = _SOURCES
    targets = _TARGETS
    skip_pairs = _SKIPPED
    requires = (PANDAS, CALAMINE, OPENPYXL, PYARROW, TABULATE, LXML)

    delimiter: Annotated[str, Field(min_length=1, max_length=1)] | None = Field(
        None, json_schema_extra=only_for("csv", "tsv")
    )
    """Character between the fields. It is used to read a CSV or TSV source and to write a CSV or
    TSV target; any other target rejects it. Empty: guessed when reading, a comma (CSV) or a tab
    (TSV) when writing."""

    encoding: str = "utf-8"
    """Text encoding of CSV and TSV input, such as cp1251. A byte-order mark in the file wins."""

    sheet: str | None = None
    """The sheet to read from XLSX, XLS and ODS: its name, or its number counted from 0. Empty:
    the first."""

    all_sheets: bool = False
    """Read every sheet of XLSX, XLS and ODS, not only one."""

    header: bool = True
    """The first row holds the column names. Off: columns are named column_1, column_2, ... when
    reading, and CSV, TSV, XLSX and ODS are written without a header row."""

    table: str | None = None
    """The SQLite table to read, or to write (data when empty). Empty on reading: the only one."""

    _source: str | None = PrivateAttr(default=None)

    @override
    def model_post_init(self, context: Any, /) -> None:
        # A stored file has no extension to tell the text formats apart by.
        self._source = (context or {}).get("source")

    @override
    def _convert(self, src: Path, target: str, work_dir: Path) -> ConverterOutput:
        self.report_progress(0.1, "read")
        reading = ReadOptions(
            delimiter=self.delimiter,
            encoding=self.encoding,
            sheet=self.sheet,
            all_sheets=self.all_sheets,
            header=self.header,
            table=self.table,
        )
        sheets = read_table(src, self._source or detect_format(src), reading)
        self.report_progress(0.6, "write")
        writing = WriteOptions(
            delimiter=self.delimiter, header=self.header, table=self.table or "data"
        )
        return ConverterOutput(files=self._write(sheets, target, work_dir, writing))

    def _write(
        self, sheets: Mapping[str, DataFrame], target: str, work_dir: Path, opts: WriteOptions
    ) -> list[Path]:
        if target in _WORKBOOKS or len(sheets) == 1:
            out = work_dir / f"out.{target}"
            write_table(sheets, target, out, opts)
            return [out]
        files: list[Path] = []
        for name, (sheet, frame) in zip(_file_names(sheets), sheets.items(), strict=True):
            out = work_dir / f"{name}.{target}"
            write_table({sheet: frame}, target, out, opts)
            files.append(out)
        return files
