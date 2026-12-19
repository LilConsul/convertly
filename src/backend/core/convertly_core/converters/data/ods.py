"""A streaming OpenDocument spreadsheet (ODF 1.2) writer.

`content.xml` is written row by row, so a large table never sits in memory as XML. The result is the
plain ODS that LibreOffice and calamine open: cells hold a value and a type, no styles.
"""

import math
import re
import zipfile
from datetime import date
from numbers import Integral, Real
from typing import IO, TYPE_CHECKING

from convertly_core.errors import ConversionFailedError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from lxml import etree  # ty: ignore[missing-module-member]
    from pandas import DataFrame

_MIMETYPE = "application/vnd.oasis.opendocument.spreadsheet"

_OFFICE = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
_TABLE = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
_TEXT = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
_MANIFEST = "urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"
_NAMESPACES = {"office": _OFFICE, "table": _TABLE, "text": _TEXT}

_MANIFEST_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<manifest:manifest xmlns:manifest="{_MANIFEST}" manifest:version="1.2">
 <manifest:file-entry manifest:full-path="/" manifest:version="1.2" manifest:media-type="{_MIMETYPE}"/>
 <manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>
</manifest:manifest>
"""

_VERSION = f"{{{_OFFICE}}}version"
_BODY = f"{{{_OFFICE}}}body"
_SPREADSHEET = f"{{{_OFFICE}}}spreadsheet"
_TYPE = f"{{{_OFFICE}}}value-type"
_VALUE = f"{{{_OFFICE}}}value"
_BOOLEAN = f"{{{_OFFICE}}}boolean-value"
_DATE = f"{{{_OFFICE}}}date-value"
_TABLE_ELEMENT = f"{{{_TABLE}}}table"
_NAME = f"{{{_TABLE}}}name"
_COLUMN = f"{{{_TABLE}}}table-column"
_REPEATED = f"{{{_TABLE}}}number-columns-repeated"
_ROW = f"{{{_TABLE}}}table-row"
_CELL = f"{{{_TABLE}}}table-cell"
_PARAGRAPH = f"{{{_TEXT}}}p"
_SPACE = f"{{{_TEXT}}}s"
_SPACES = f"{{{_TEXT}}}c"
_TAB = f"{{{_TEXT}}}tab"
_LINE_BREAK = f"{{{_TEXT}}}line-break"

# What XML 1.0 cannot hold: control characters (not tab, line feed and carriage return), lone
# surrogates and U+FFFE/U+FFFF.
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
# ODF collapses runs of white space in `text:p`: spaces, tabs and line ends are split off the text
_WHITE_SPACE = re.compile(r"( +|\t|\r\n|\r|\n)")
# A float holds an integer exactly up to 2**53; a bigger one is written as text, so no digit is lost
_MAX_EXACT_INT = 2**53


class _ControlCharacterError(Exception):
    """A text XML cannot hold; `_write_sheet` adds the sheet's name."""


def write_ods(sheets: Mapping[str, DataFrame], path: Path, *, header: bool) -> None:
    """Write one sheet per frame, in order; with `header`, a first row of the column names.

    Numbers (Python, numpy and pandas) are number cells, except an integer beyond 2**53, which
    would lose digits in a float and is written as text. In a text, runs of spaces, tabs and line
    ends are kept (`text:s`, `text:tab`, `text:line-break`; a lone carriage return or a CRLF is one line
    break). A value that is no scalar, such as a list, is written as its `str`.

    Raises:
        ConversionFailedError: A sheet name or a text has a control character, which XML cannot
            hold.
    """
    with zipfile.ZipFile(path, "w") as z:
        # The format wants `mimetype` first and stored, so that file(1) and others can sniff it.
        z.writestr(zipfile.ZipInfo("mimetype"), _MIMETYPE, compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/manifest.xml", _MANIFEST_XML, compress_type=zipfile.ZIP_DEFLATED)
        info = zipfile.ZipInfo("content.xml")
        info.compress_type = zipfile.ZIP_DEFLATED
        with z.open(info, "w", force_zip64=True) as out:
            _write_content(out, sheets, header=header)


def _write_content(out: IO[bytes], sheets: Mapping[str, DataFrame], *, header: bool) -> None:
    from lxml import etree  # ty: ignore[missing-module-member]

    with etree.xmlfile(out, encoding="UTF-8") as xf:
        xf.write_declaration()
        with (
            xf.element(f"{{{_OFFICE}}}document-content", {_VERSION: "1.2"}, nsmap=_NAMESPACES),
            xf.element(_BODY),
            xf.element(_SPREADSHEET),
        ):
            for name, frame in sheets.items():
                _write_sheet(xf, name, frame, header=header)


def _write_sheet(xf: etree.xmlfile, name: str, frame: DataFrame, *, header: bool) -> None:
    from lxml import etree  # ty: ignore[missing-module-member]

    if _INVALID_XML.search(name):
        raise ConversionFailedError(
            f"The sheet name {name!r} has a control character, which a spreadsheet cannot hold"
        )
    with xf.element(_TABLE_ELEMENT, {_NAME: name}):
        if len(frame.columns):
            xf.write(
                etree.Element(_COLUMN, {_REPEATED: str(len(frame.columns))}, nsmap=_NAMESPACES)
            )
        try:
            if header:
                xf.write(_row(map(str, frame.columns)))
            for values in frame.itertuples(index=False, name=None):
                xf.write(_row(values))
        except _ControlCharacterError:
            raise ConversionFailedError(
                f"The sheet {name!r} has a control character, which a spreadsheet cannot hold"
            ) from None


def _row(values: Iterable[object]) -> etree._Element:
    from lxml import etree  # ty: ignore[missing-module-member]

    row = etree.Element(_ROW, nsmap=_NAMESPACES)
    for value in values:
        _cell(etree.SubElement(row, _CELL), value)
    return row


def _cell(cell: etree._Element, value: object) -> None:
    match value:
        case str():
            _text(cell, value)
        case bool():
            _boolean(cell, value=value)
        case Integral():  # int, and numpy and pandas integers
            _integer(cell, int(value))
        case Real():  # float, and numpy and pandas floats
            _real(cell, float(value))
        case _:
            _other(cell, value)


def _boolean(cell: etree._Element, *, value: bool) -> None:
    cell.set(_TYPE, "boolean")
    cell.set(_BOOLEAN, "true" if value else "false")


def _integer(cell: etree._Element, value: int) -> None:
    if abs(value) > _MAX_EXACT_INT:
        _text(cell, str(value))
        return
    cell.set(_TYPE, "float")
    cell.set(_VALUE, str(value))


def _real(cell: etree._Element, value: float) -> None:
    if math.isnan(value):  # NaN: an empty cell
        return
    if math.isinf(value):  # ODF has no infinity
        _text(cell, str(value))
        return
    cell.set(_TYPE, "float")
    cell.set(_VALUE, repr(value))


def _other(cell: etree._Element, value: object) -> None:
    from numpy import bool_
    from pandas import isna
    from pandas.api.types import is_scalar

    if isinstance(value, bool_):
        _boolean(cell, value=bool(value))
    elif value is None:  # an empty cell
        return
    elif not is_scalar(value):  # a list, a dict, an array: `isna` would not give one answer
        _text(cell, str(value))
    elif isna(value):  # NaT, NA and the like: an empty cell
        return
    elif isinstance(value, date):  # a datetime is a date
        cell.set(_TYPE, "date")
        cell.set(_DATE, value.isoformat())
    else:
        _text(cell, str(value))


def _text(cell: etree._Element, value: str) -> None:
    from lxml import etree  # ty: ignore[missing-module-member]

    if _INVALID_XML.search(value):
        raise _ControlCharacterError
    cell.set(_TYPE, "string")
    paragraph = etree.SubElement(cell, _PARAGRAPH)
    parts = _WHITE_SPACE.split(value)  # text, separator, text, ..., text
    if len(parts) == 1:
        paragraph.text = value
        return
    last: etree._Element | None = None
    for index, part in enumerate(parts):
        if not part:
            continue
        lone_space = part == " " and parts[index - 1] and parts[index + 1]  # ODF keeps it
        if index % 2 == 0 or lone_space:
            _append(paragraph, last, part)
        else:
            last = _white_space(paragraph, part)


def _append(paragraph: etree._Element, last: etree._Element | None, text: str) -> None:
    """Add `text` after the last child, or as the paragraph's own text."""
    if last is None:
        paragraph.text = (paragraph.text or "") + text
    else:
        last.tail = (last.tail or "") + text


def _white_space(paragraph: etree._Element, part: str) -> etree._Element:
    from lxml import etree  # ty: ignore[missing-module-member]

    match part[0]:
        case " ":
            element = etree.SubElement(paragraph, _SPACE)
            if len(part) > 1:
                element.set(_SPACES, str(len(part)))
        case "\t":
            element = etree.SubElement(paragraph, _TAB)
        case _:
            element = etree.SubElement(paragraph, _LINE_BREAK)
    return element
