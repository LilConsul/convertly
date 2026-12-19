"""Refusing a spreadsheet by the extent of its cells before calamine builds its grid.

calamine (through pandas) makes a dense grid of the bounding box of a sheet's cells, from A1 to the
last one. A few bytes of XML can ask for billions of cells: one cell at `XFD1048576`, or an ODS cell
repeated 3000 times in a row that is repeated 3000 times. So the cell limit has to be checked on what
the file says, before the read, not on the frame afterwards.

This module streams the XML of a zip based workbook (XLSX, ODS) and counts, per sheet, the rows times
the columns up to the last cell that holds something. It trusts no summary of the file (an XLSX
`<dimension>` is not read), and it never builds a tree: elements are cleared as they are done. A
legit file ends its rows with a huge run of empty cells (an ODS has 1024 or 16384 columns repeated),
and that is no data. The BIFF format of XLS is not a zip and is not scanned (a known gap).
"""

import functools
import zipfile
import zlib
from typing import TYPE_CHECKING
from urllib.parse import urljoin

from convertly_core.errors import InputTooLargeError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from lxml import etree  # ty: ignore[missing-module-member]

# The most XML (uncompressed, over the whole file) that a workbook may hold before it is read: the
# scan, and calamine's own read, take time and memory in proportion to it. 2 GiB is some 25 million
# cells of XLSX, well past what a worker could hold anyway.
MAX_UNCOMPRESSED_BYTES = 2 * 1024**3

_CHUNK = 64 * 1024
_PRUNE_MASK = 1023  # every 1024th element
_DIGITS = "0123456789"

_WORKBOOK = "xl/workbook.xml"
_WORKBOOK_RELS = "xl/_rels/workbook.xml.rels"
_ODS_CONTENT = "content.xml"

_ODF_TABLE = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
_ODF_OFFICE = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
_ODS_SPREADSHEET = f"{{{_ODF_OFFICE}}}spreadsheet"
_ODS_TABLE = f"{{{_ODF_TABLE}}}table"
_ODS_ROW = f"{{{_ODF_TABLE}}}table-row"
_ODS_CELL = f"{{{_ODF_TABLE}}}table-cell"
_ODS_COVERED = f"{{{_ODF_TABLE}}}covered-table-cell"
_ODS_NAME = f"{{{_ODF_TABLE}}}name"
_ODS_ROWS_REPEATED = f"{{{_ODF_TABLE}}}number-rows-repeated"
_ODS_COLUMNS_REPEATED = f"{{{_ODF_TABLE}}}number-columns-repeated"
_ODS_VALUE_TYPE = f"{{{_ODF_OFFICE}}}value-type"


def check_extents(
    src: Path, pick: Callable[[list[str]], list[str]], check: Callable[[int], None]
) -> None:
    """Refuse a workbook whose sheets to read have too many cells, before calamine reads them.

    `pick` gets the names of the sheets and returns those that will be read, repeats included.
    The cells of all of them count together, and `check` (which raises `InputTooLargeError` for a
    count over the limit) gets the count, so far, as the scan goes. A file that is not a zip (an XLS)
    is not checked.

    Raises:
        InputTooLargeError: The picked sheets have more cells than `max_table_cells`, or the
            workbook holds more than `MAX_UNCOMPRESSED_BYTES` of XML.
        ValueError: The file is a zip but no workbook that this can read. (Anything `pick` raises
            goes through.)
    """
    if not zipfile.is_zipfile(src):
        return  # an XLS (BIFF): not parsed here, so a crafted one still builds its grid unchecked
    try:
        with zipfile.ZipFile(src) as z:
            _check_zip(z, pick, check)
    except (RuntimeError, NotImplementedError, EOFError, zlib.error) as exc:  # encrypted, damaged
        raise ValueError("The workbook cannot be read") from exc


def _check_zip(
    z: zipfile.ZipFile, pick: Callable[[list[str]], list[str]], check: Callable[[int], None]
) -> None:
    size = sum(info.file_size for info in z.infolist())
    if size > MAX_UNCOMPRESSED_BYTES:
        raise InputTooLargeError(
            f"The file holds {size:,} bytes uncompressed; the most read is "
            f"{MAX_UNCOMPRESSED_BYTES:,}"
        )
    names = set(z.namelist())
    if _WORKBOOK in names:
        _check_xlsx(z, pick, check)
    elif _ODS_CONTENT in names:
        _check_ods(z, pick, check)
    else:
        raise ValueError("Not a workbook")


def _chunks(
    z: zipfile.ZipFile, member: str, tags: tuple[str, ...]
) -> Iterator[Iterator[tuple[str, etree._Element]]]:
    """The end events of `tags` in a member, a batch for each chunk read.

    The parser opens no file or address, and does not expand entities.
    """
    from lxml import etree  # ty: ignore[missing-module-member]

    parser = etree.XMLPullParser(
        events=("end",),
        tag=tags,
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        huge_tree=False,
        collect_ids=False,
    )
    with z.open(member) as stream:
        while chunk := stream.read(_CHUNK):
            parser.feed(chunk)
            yield parser.read_events()
    parser.close()
    yield parser.read_events()


def _events(z: zipfile.ZipFile, member: str, tag: str) -> Iterator[etree._Element]:
    """The elements `tag` of a small member, for a file's own structure."""
    for events in _chunks(z, member, (tag,)):
        for _, element in events:
            yield element


def _prune(element: etree._Element) -> None:
    """Drop the siblings before an element that is done with, so a long row or sheet stays flat."""
    parent = element.getparent()
    if parent is not None:
        while element.getprevious() is not None:
            del parent[0]


def _check_xlsx(
    z: zipfile.ZipFile, pick: Callable[[list[str]], list[str]], check: Callable[[int], None]
) -> None:
    sheets = _xlsx_sheets(z)
    parts: dict[str, str] = {}
    for name, part in sheets:
        parts.setdefault(name, part)  # calamine takes the first of equal names
    total = 0
    for name in pick([name for name, _ in sheets]):
        total += _xlsx_cells(z, parts[name], total, check)


def _xlsx_sheets(z: zipfile.ZipFile) -> list[tuple[str, str]]:
    """The workbook's sheets in order: their names and the zip members that hold them."""
    targets = {
        element.get("Id"): element.get("Target", "")
        for element in _events(z, _WORKBOOK_RELS, "{*}Relationship")
        if element.get("TargetMode") != "External"
    }
    members = set(z.namelist())
    sheets: list[tuple[str, str]] = []
    for element in _events(z, _WORKBOOK, "{*}sheet"):
        # The id is in a namespace that differs between the strict and the transitional format
        rid = next((value for key, value in element.attrib.items() if key.endswith("}id")), None)
        target = targets.get(rid)
        name = element.get("name")
        if name is None or target is None:
            raise ValueError("A sheet has no name or no part")
        part = urljoin(_WORKBOOK, target).lstrip("/")  # relative to `xl/`, or absolute
        if part not in members:
            raise ValueError("A sheet has no part")
        sheets.append((name, part))
    return sheets


@functools.lru_cache(maxsize=4096)
def _column(letters: str) -> int:
    """The number of a column named like `AB` (1-based)."""
    if not (letters.isascii() and letters.isalpha()):
        raise ValueError(f"Bad cell reference {letters!r}")
    number = 0
    for letter in letters.upper():
        number = number * 26 + ord(letter) - 64
    return number


def _xlsx_cells(z: zipfile.ZipFile, part: str, before: int, check: Callable[[int], None]) -> int:
    """Rows times columns of a sheet, up to its last cell with a value or a formula.

    `check` gets `before` plus the sheet's cells so far each time they grow. Only the end of an
    element is looked at, which is half the events: a row ends after its cells, so a cell with no
    reference takes its row from its parent, or from the rows that ended before it.
    """
    rows = columns = 0
    row = column = 0  # the last row that ended; the cells so far in the open row
    seen = 0
    for events in _chunks(z, part, ("{*}row", "{*}c")):
        for _, element in events:
            seen += 1
            if element.tag[-1] == "c":  # a cell, not a row
                reference = element.get("r")
                if reference is None:  # it follows the one before it
                    column += 1
                    cell_row = int(element.getparent().get("r") or row + 1)
                else:
                    letters = reference.rstrip(_DIGITS)
                    column = _column(letters)
                    cell_row = int(reference[len(letters) :])
                if len(element) and (cell_row > rows or column > columns):  # it holds something
                    rows = max(rows, cell_row)
                    columns = max(columns, column)
                    check(before + rows * columns)
            else:
                row = int(element.get("r") or row + 1)
                column = 0
            element.clear()
            if not seen & _PRUNE_MASK:
                _prune(element)
    return rows * columns


def _check_ods(
    z: zipfile.ZipFile, pick: Callable[[list[str]], list[str]], check: Callable[[int], None]
) -> None:
    """Count the cells of every table, then add up those that `pick` names.

    Which are picked is known only from all the names (one may be picked by its number), so no
    table can be refused before the end. A table is in `office:spreadsheet`; one anywhere else is
    counted with the table it is in.
    """
    names: list[str] = []
    cells: dict[str, int] = {}
    rows = columns = 0  # of the table so far: up to the last cell with a value
    row = 0  # rows done
    column = last = 0  # in the row: cells done, and the end of the last one with a value
    seen = 0
    tags = (_ODS_TABLE, _ODS_ROW, _ODS_CELL, _ODS_COVERED)
    for events in _chunks(z, _ODS_CONTENT, tags):
        for _, element in events:
            seen += 1
            tag = element.tag
            if tag == _ODS_ROW:
                row += max(int(element.get(_ODS_ROWS_REPEATED) or 1), 1)
                if last:
                    rows, columns = row, max(columns, last)
                column = last = 0
            elif tag == _ODS_TABLE:
                parent = element.getparent()
                if parent is not None and parent.tag == _ODS_SPREADSHEET:
                    name = element.get(_ODS_NAME) or ""
                    names.append(name)
                    cells.setdefault(name, rows * columns)  # calamine takes the first of a name
                    rows = columns = row = column = last = 0
            else:  # a cell, or one covered by a merged cell
                column += max(int(element.get(_ODS_COLUMNS_REPEATED) or 1), 1)
                if len(element) or element.get(_ODS_VALUE_TYPE) is not None:
                    last = column
            element.clear()
            if not seen & _PRUNE_MASK:
                _prune(element)
    check(sum(cells[name] for name in pick(names)))
