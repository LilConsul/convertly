"""Reading a table file into pandas DataFrames, one per sheet (one, named `data`, for the rest)."""

import codecs
import csv
import io
import json
import re
import warnings
import zipfile
from dataclasses import dataclass
from typing import TYPE_CHECKING, NoReturn

from convertly_core.converters.data import sqlite
from convertly_core.converters.data.extents import check_extents
from convertly_core.core_settings import core_settings
from convertly_core.errors import (
    ErrorDetail,
    InputTooLargeError,
    InvalidInputError,
    InvalidOptionsError,
)
from convertly_core.formats.detection import HEAD_SIZE, text_encoding

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Callable
    from pathlib import Path

    from pandas import DataFrame

    type Reader = Callable[[Path, ReadOptions], dict[str, DataFrame]]

_SNIFF_SIZE = 64 * 1024
_XML_DECLARED_ENCODING = re.compile(rb"""^<\?xml[^>]*?\sencoding\s*=\s*["']([^"']+)["']""")
_NOT_RECORDS = "JSON must be a list of records; nested JSON is not tabular"
_NOT_A_RECORD = "Every line of a JSON Lines file must be a JSON object"


@dataclass(frozen=True, slots=True)
class ReadOptions:
    """What the reader needs from the converter's options."""

    delimiter: str | None
    encoding: str
    sheet: str | None
    all_sheets: bool
    header: bool
    table: str | None


def check_cells(count: int) -> None:
    """Refuse a table with more cells (rows times columns) than `max_table_cells`.

    Raises:
        InputTooLargeError: `count` is over the limit.
    """
    limit = core_settings.max_table_cells
    if count > limit:
        raise InputTooLargeError(f"The table has {count:,} cells; the limit is {limit:,}")


def read_table(src: Path, source: str, opts: ReadOptions) -> dict[str, DataFrame]:
    """Read `src`, a file of the format `source`.

    Returns:
        The frames by name: the sheet's name for a spreadsheet, else `data`. With `opts.header`
        false, the columns are `column_1` to `column_n`.

    Raises:
        InvalidInputError: The file cannot be read as `source`.
        InvalidOptionsError: The encoding, sheet or table is not one there is.
        InputTooLargeError: A table has more cells than `max_table_cells`.
    """
    try:
        frames = _READERS[source](src, opts)
    except _library_errors() as exc:
        raise InvalidInputError(f"Cannot read {src.name} as {source}") from exc
    for frame in frames.values():
        if not opts.header:
            frame.columns = [f"column_{n}" for n in range(1, len(frame.columns) + 1)]
        check_cells(frame.size)
    return frames


def _library_errors() -> tuple[type[BaseException], ...]:
    import sqlite3

    import pyarrow as pa
    import python_calamine
    from lxml import etree  # ty: ignore[missing-module-member]

    return (  # ty: ignore[unsound-return]
        ValueError,  # and so pandas' ParserError, pyarrow's ArrowInvalid, JSON and Unicode errors
        pa.ArrowException,  # the rest of pyarrow's, such as ArrowNotImplementedError
        python_calamine.CalamineError,
        zipfile.BadZipFile,
        etree.XMLSyntaxError,
        sqlite3.DatabaseError,
        RecursionError,  # JSON nested too deeply
    )


def _bad_option(name: str, message: str) -> NoReturn:
    raise InvalidOptionsError(
        message, errors=[ErrorDetail(loc=(name,), msg=message, type="value_error")]
    )


def _decode(src: Path, opts: ReadOptions) -> str:
    """The file's text: its byte-order mark names the encoding, else `opts.encoding` does."""
    try:
        codecs.lookup(opts.encoding)
    except LookupError:
        _bad_option("encoding", f"Unknown encoding {opts.encoding!r}")
    data = src.read_bytes()
    encoding = text_encoding(data[:HEAD_SIZE])
    if encoding == "utf-8-sig" and not data.startswith(codecs.BOM_UTF8):
        encoding = opts.encoding
    try:
        return data.decode(encoding)
    except LookupError:  # a codec that is not for text, such as rot13
        _bad_option("encoding", f"{opts.encoding!r} is not a text encoding")
    except UnicodeDecodeError:
        raise InvalidInputError(
            f"{src.name} is not {encoding} text; set the encoding option, such as cp1251"
        ) from None


def _read_delimited(src: Path, opts: ReadOptions, fallback: str) -> dict[str, DataFrame]:
    import pandas as pd
    from pandas.errors import ParserWarning

    text = _decode(src, opts)
    delimiter = opts.delimiter or _sniff(text, fallback)
    try:
        with warnings.catch_warnings():
            # A first row wider than the header would shift the columns and make an index
            warnings.simplefilter("error", ParserWarning)
            frame = pd.read_csv(
                io.StringIO(text),
                sep=delimiter,
                header=0 if opts.header else None,
                index_col=False,
                engine="c" if len(delimiter) == 1 else "python",  # a longer one is a regex
                keep_default_na=False,  # "NA" and "null" are text; only a blank cell is missing
                na_values=[""],
                dtype_backend="numpy_nullable",  # an integer column with a blank stays integer
            )
    except ParserWarning as exc:
        raise InvalidInputError("A row has more fields than the header") from exc
    except re.error as exc:
        _bad_option("delimiter", f"The delimiter {delimiter!r} is not valid: {exc}")
    return {"data": frame}


def _sniff(text: str, fallback: str) -> str:
    try:
        return csv.Sniffer().sniff(text[:_SNIFF_SIZE], ",;\t|").delimiter
    except csv.Error:
        return fallback


def _read_csv(src: Path, opts: ReadOptions) -> dict[str, DataFrame]:
    return _read_delimited(src, opts, ",")


def _read_tsv(src: Path, opts: ReadOptions) -> dict[str, DataFrame]:
    return _read_delimited(src, opts, "\t")


def _records(items: object, message: str) -> dict[str, DataFrame]:
    import pandas as pd

    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise InvalidInputError(message)
    return {"data": pd.DataFrame.from_records(items)}


def _read_json(src: Path, opts: ReadOptions) -> dict[str, DataFrame]:
    return _records(json.loads(_decode(src, opts)), _NOT_RECORDS)


def _read_jsonl(src: Path, opts: ReadOptions) -> dict[str, DataFrame]:
    lines = _decode(src, opts).split("\n")  # a JSON text has no raw line breaks in it
    return _records([json.loads(line) for line in lines if line.strip()], _NOT_A_RECORD)


def _read_spreadsheet(src: Path, opts: ReadOptions) -> dict[str, DataFrame]:
    import pandas as pd

    # calamine builds the dense bounding box of a sheet's cells, so the limit is checked on the
    # cells' extent first, in the file's XML. Not for an XLS: its BIFF is not parsed here (a gap).
    check_extents(src, lambda names: _pick_sheets(src, names, opts), check_cells)
    with pd.ExcelFile(src, engine="calamine") as book:
        names = [str(name) for name in book.sheet_names]
        header = 0 if opts.header else None
        return {
            name: pd.read_excel(
                book,
                sheet_name=name,
                header=header,
                keep_default_na=False,  # "NA" and "null" are text; only a blank cell is missing
                na_values=[""],
                dtype_backend="numpy_nullable",  # an integer column with a blank stays integer
            )
            for name in _pick_sheets(src, names, opts)
        }


def _pick_sheets(src: Path, names: list[str], opts: ReadOptions) -> list[str]:
    return names if opts.all_sheets else [_pick_sheet(src, names, opts.sheet)]


def _pick_sheet(src: Path, names: list[str], sheet: str | None) -> str:
    """`sheet` is a name, else a 0-based index when it is all digits; None is the first.

    A name wins, so a sheet called `2026` is found by its name.
    """
    if not names:
        raise InvalidInputError(f"{src.name} has no sheets")
    if sheet is None:
        return names[0]
    if sheet in names:
        return sheet
    if sheet.isascii() and sheet.isdigit() and int(sheet) < len(names):
        return names[int(sheet)]
    _bad_option("sheet", f"There is no sheet {sheet!r}; the sheets are: {', '.join(names)}")


def _read_parquet(src: Path, _opts: ReadOptions) -> dict[str, DataFrame]:
    import pandas as pd
    import pyarrow.parquet as pq

    with pq.ParquetFile(src) as parquet:
        check_cells(parquet.metadata.num_rows * parquet.metadata.num_columns)
    return {"data": pd.read_parquet(src)}


def _read_feather(src: Path, _opts: ReadOptions) -> dict[str, DataFrame]:
    import pandas as pd
    import pyarrow as pa
    from pyarrow import ipc

    with pa.memory_map(str(src)) as mapped:
        reader = ipc.open_file(mapped)
        check_cells(
            reader.count_rows() * len(reader.schema)
        )  # from the footer, no batch is decoded
    return {"data": pd.read_feather(src)}


def _read_sqlite(src: Path, opts: ReadOptions) -> dict[str, DataFrame]:
    import pandas as pd

    conn = sqlite.open_readonly(src)
    try:
        name = _pick_table(conn, opts.table)
        quoted = '"' + name.replace('"', '""') + '"'
        query = f"select * from {quoted}"  # noqa: S608 - `name` is one of the file's tables
        columns = len(conn.execute(f"{query} limit 0").description)
        rows = conn.execute(f"select count(*) from {quoted}").fetchone()[0]  # noqa: S608
        check_cells(rows * columns)
        return {"data": pd.read_sql_query(query, conn)}
    finally:
        conn.close()


def _pick_table(conn: sqlite3.Connection, table: str | None) -> str:
    names = sqlite.table_names(conn)
    if not names:
        raise InvalidInputError("The database has no tables")
    if table is None:
        if len(names) > 1:
            raise InvalidInputError(
                "The database has several tables; choose one with the table option: "
                + ", ".join(names)
            )
        return names[0]
    if table not in names:
        _bad_option("table", f"There is no table {table!r}; the tables are: {', '.join(names)}")
    return table


def _read_xml(src: Path, _opts: ReadOptions) -> dict[str, DataFrame]:
    import pandas as pd

    # pandas tells lxml the text is UTF-8, which wins over the file's own encoding, so decode here
    return {"data": pd.read_xml(io.StringIO(_decode_xml(src)), parser="lxml")}


def _decode_xml(src: Path) -> str:
    """The file's text: its byte-order mark names the encoding, else its XML declaration does."""
    data = src.read_bytes()
    head = data[:HEAD_SIZE]
    encoding = text_encoding(head)
    if encoding == "utf-8-sig" and (declared := _XML_DECLARED_ENCODING.match(head)):
        encoding = declared[1].decode("ascii", "replace")
    try:
        return data.decode(encoding).removeprefix("\ufeff")
    except LookupError:
        raise InvalidInputError(
            f"Cannot read {src.name} as xml: unknown encoding {encoding!r}"
        ) from None


def _read_html(src: Path, _opts: ReadOptions) -> dict[str, DataFrame]:
    import pandas as pd

    tables = pd.read_html(
        io.BytesIO(src.read_bytes()),  # ty: ignore[invalid-argument-type]
        flavor="lxml",
        keep_default_na=False,  # "NA" and "null" are text; only a blank cell is missing
        na_values=[""],
        dtype_backend="numpy_nullable",  # an integer column with a blank stays integer
    )
    return {"data": tables[0]}


_READERS: dict[str, Reader] = {
    "csv": _read_csv,
    "tsv": _read_tsv,
    "json": _read_json,
    "jsonl": _read_jsonl,
    "xlsx": _read_spreadsheet,
    "xls": _read_spreadsheet,
    "ods": _read_spreadsheet,
    "parquet": _read_parquet,
    "feather": _read_feather,
    "sqlite": _read_sqlite,
    "xml": _read_xml,
    "html": _read_html,
}
