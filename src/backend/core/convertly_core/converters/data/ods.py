"""A streaming OpenDocument spreadsheet (ODF 1.2) writer.

`content.xml` is written row by row, so a large table never sits in memory as XML. The result is the
plain ODS that LibreOffice and calamine open: cells hold a value and a type, no styles.
"""

import math
import zipfile
from datetime import date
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


def write_ods(sheets: Mapping[str, DataFrame], path: Path, *, header: bool) -> None:
    """Write one sheet per frame, in order; with `header`, a first row of the column names.

    Raises:
        ConversionFailedError: A text has a control character, which XML cannot hold.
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
        except ValueError:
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
            cell.set(_TYPE, "boolean")
            cell.set(_BOOLEAN, "true" if value else "false")
        case int() | float():
            _number(cell, value)
        case _:
            _other(cell, value)


def _number(cell: etree._Element, value: float) -> None:
    if math.isnan(value):  # NaN: an empty cell
        return
    if value in (float("inf"), float("-inf")):  # ODF has no infinity
        _text(cell, str(value))
        return
    cell.set(_TYPE, "float")
    cell.set(_VALUE, repr(value))


def _other(cell: etree._Element, value: object) -> None:
    from pandas import isna

    if value is None or isna(value):  # NaT, NA and the like: an empty cell
        return
    if isinstance(value, date):  # a datetime is a date
        cell.set(_TYPE, "date")
        cell.set(_DATE, value.isoformat())
        return
    _text(cell, str(value))


def _text(cell: etree._Element, value: str) -> None:
    from lxml import etree  # ty: ignore[missing-module-member]

    cell.set(_TYPE, "string")
    etree.SubElement(cell, _PARAGRAPH).text = value
