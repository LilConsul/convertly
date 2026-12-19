"""The guard that refuses a spreadsheet by its cells' extent before calamine builds its grid."""

import zipfile
from dataclasses import replace
from typing import TYPE_CHECKING

import pandas as pd
import pytest

from convertly_core.converters.data import extents
from convertly_core.converters.data.ods import _MANIFEST_XML, _MIMETYPE
from convertly_core.converters.data.readers import ReadOptions, read_table
from convertly_core.core_settings import CoreSettings
from convertly_core.errors import InputTooLargeError, InvalidInputError, InvalidOptionsError

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

DEFAULTS = ReadOptions(
    delimiter=None, encoding="utf-8", sheet=None, all_sheets=False, header=True, table=None
)

_ODS_HEAD = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.2">'
    "<office:body><office:spreadsheet>"
)
_ODS_TAIL = "</office:spreadsheet></office:body></office:document-content>"
_TEXT = '<table:table-cell office:value-type="string"><text:p>x</text:p></table:table-cell>'


def opts(**changes: object) -> ReadOptions:
    return replace(DEFAULTS, **changes)


@pytest.fixture(autouse=True)
def small_limit(use_core_settings):
    use_core_settings(CoreSettings(max_table_cells=100))


@pytest.fixture
def no_calamine(monkeypatch):
    """Fail the test when calamine is reached: the guard must refuse before it."""

    def fail(*_args, **_kwargs):
        raise AssertionError("calamine must not be reached")

    monkeypatch.setattr(pd, "read_excel", fail)
    monkeypatch.setattr(pd, "ExcelFile", fail)


def _xlsx(tmp_path: Path, sheets: Mapping[str, Mapping[str, object]]) -> Path:
    """A workbook with the given cells, such as `{"S": {"A1": "x", "XFD1048576": "y"}}`."""
    from openpyxl import Workbook

    book = Workbook()
    book.remove(book.active)
    for name, cells in sheets.items():
        sheet = book.create_sheet(name)
        for ref, value in cells.items():
            sheet[ref] = value
    path = tmp_path / "book.xlsx"
    book.save(path)
    return path


def _rewrite(path: Path, member: str, change: Mapping[str, str]) -> None:
    """Replace text in one member of the zip."""
    with zipfile.ZipFile(path) as z:
        members = {info.filename: z.read(info) for info in z.infolist()}
    text = members[member].decode()
    for old, new in change.items():
        assert old in text
        text = text.replace(old, new)
    members[member] = text.encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)


def _table(name: str, *rows: str) -> str:
    return f'<table:table table:name="{name}">{"".join(rows)}</table:table>'


def _row(*cells: str, repeated: int = 1) -> str:
    return f'<table:table-row table:number-rows-repeated="{repeated}">{"".join(cells)}</table:table-row>'


def _empty(repeated: int) -> str:
    return f'<table:table-cell table:number-columns-repeated="{repeated}"/>'


def _ods(tmp_path: Path, *tables: str) -> Path:
    path = tmp_path / "book.ods"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), _MIMETYPE, compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/manifest.xml", _MANIFEST_XML)
        z.writestr("content.xml", _ODS_HEAD + "".join(tables) + _ODS_TAIL)
    return path


@pytest.mark.usefixtures("no_calamine")
def test_xlsx_far_cell_is_refused_before_calamine(tmp_path):
    path = _xlsx(tmp_path, {"S": {"A1": "x", "XFD1048576": "y"}})
    assert path.stat().st_size < 10_000
    with pytest.raises(InputTooLargeError, match="cells"):
        read_table(path, "xlsx", opts())


@pytest.mark.usefixtures("no_calamine")
def test_xlsx_far_row_and_far_column_are_refused(tmp_path):
    for ref in ("A1048576", "XFD1"):
        path = _xlsx(tmp_path, {"S": {"A1": "x", ref: "y"}})
        with pytest.raises(InputTooLargeError):
            read_table(path, "xlsx", opts())


@pytest.mark.usefixtures("no_calamine")
def test_xlsx_dimension_is_not_trusted(tmp_path):
    path = _xlsx(tmp_path, {"S": {"A1": "x", "XFD1048576": "y"}})
    _rewrite(path, "xl/worksheets/sheet1.xml", {'ref="A1:XFD1048576"': 'ref="A1"'})
    with pytest.raises(InputTooLargeError):
        read_table(path, "xlsx", opts())


@pytest.mark.usefixtures("no_calamine")
def test_xlsx_cells_without_references_count(tmp_path):
    path = _xlsx(tmp_path, {"S": {"A1": "x"}})
    cell = '<c t="inlineStr"><is><t>x</t></is></c>'
    row = f"<row>{cell * 20}</row>"
    sheet_data = "<sheetData>" + row * 10 + "</sheetData>"  # 10 rows of 20 cells
    with zipfile.ZipFile(path) as z:
        text = z.read("xl/worksheets/sheet1.xml").decode()
    _rewrite(path, "xl/worksheets/sheet1.xml", {text[text.index("<sheetData>") :]: sheet_data})
    with pytest.raises(InputTooLargeError, match="cells"):
        read_table(path, "xlsx", opts())


def test_xlsx_ordinary_file_reads(tmp_path, use_core_settings):
    use_core_settings(CoreSettings(max_table_cells=20))
    cells = {"A1": "a", "B1": "b", "A2": 1, "B2": 2, "A3": 3, "B3": 4}
    frame = read_table(_xlsx(tmp_path, {"S": cells}), "xlsx", opts())["S"]
    assert frame["b"].tolist() == [2, 4]


def test_xlsx_empty_styled_cells_are_not_data(tmp_path):
    from openpyxl import load_workbook
    from openpyxl.styles import PatternFill

    path = _xlsx(tmp_path, {"S": {"A1": "a", "A2": 1}})
    book = load_workbook(path)
    book["S"]["XFD1048576"].fill = PatternFill("solid", fgColor="FFFF00")  # a style, no value
    book.save(path)
    assert read_table(path, "xlsx", opts())["S"]["a"].tolist() == [1]


def test_xlsx_only_the_chosen_sheet_counts(tmp_path):
    path = _xlsx(
        tmp_path,
        {"Big": {"A1": "x", "XFD1048576": "y"}, "Small": {"A1": "a", "A2": 1}},
    )
    assert read_table(path, "xlsx", opts(sheet="Small"))["Small"]["a"].tolist() == [1]
    assert read_table(path, "xlsx", opts(sheet="1"))["Small"]["a"].tolist() == [1]
    with pytest.raises(InputTooLargeError):
        read_table(path, "xlsx", opts(sheet="Big"))
    with pytest.raises(InputTooLargeError):
        read_table(path, "xlsx", opts())  # the first
    with pytest.raises(InputTooLargeError):
        read_table(path, "xlsx", opts(all_sheets=True))


@pytest.mark.usefixtures("no_calamine")
def test_xlsx_all_sheets_are_counted_together(tmp_path):
    # each sheet has 60 cells, so the second one goes over 100 with the first's
    cells = {f"{col}{row}": 1 for col in "ABCDEFGHIJ" for row in range(1, 7)}  # 60 cells
    path = _xlsx(tmp_path, {"One": cells, "Two": cells})
    with pytest.raises(InputTooLargeError, match="cells"):
        read_table(path, "xlsx", opts(all_sheets=True))


def test_xlsx_each_sheet_alone_is_within_the_limit(tmp_path):
    cells = {f"{col}{row}": 1 for col in "ABCDEFGHIJ" for row in range(1, 7)}
    path = _xlsx(tmp_path, {"One": cells, "Two": cells})
    assert list(read_table(path, "xlsx", opts(sheet="Two"))) == ["Two"]


def test_xlsx_missing_sheet_is_still_an_option_error(tmp_path):
    path = _xlsx(tmp_path, {"S": {"A1": "x"}})
    with pytest.raises(InvalidOptionsError, match="S"):
        read_table(path, "xlsx", opts(sheet="Nope"))


@pytest.mark.usefixtures("no_calamine")
def test_ods_repeated_cells_are_refused_before_calamine(tmp_path):
    cell = '<table:table-cell office:value-type="float" office:value="1" table:number-columns-repeated="3000"/>'
    path = _ods(tmp_path, _table("S", _row(cell, repeated=3000)))
    assert path.stat().st_size < 2_000
    with pytest.raises(InputTooLargeError, match="9,000,000"):
        read_table(path, "ods", opts())


@pytest.mark.usefixtures("no_calamine")
def test_ods_repeated_rows_of_data_are_refused(tmp_path):
    path = _ods(tmp_path, _table("S", _row(_TEXT, repeated=5_000_000)))
    with pytest.raises(InputTooLargeError):
        read_table(path, "ods", opts())


def test_ods_trailing_empty_cells_and_rows_are_not_data(tmp_path, use_core_settings):
    use_core_settings(CoreSettings(max_table_cells=6))
    rows = [
        _row(_TEXT, _TEXT, _empty(16384)),
        _row(_TEXT, _TEXT, _empty(1024)),
        _row(_TEXT, _TEXT, _empty(16384)),
        _row(_empty(16384), repeated=1_048_573),
    ]
    frame = read_table(_ods(tmp_path, _table("S", *rows)), "ods", opts(header=False))["S"]
    assert frame.shape == (3, 2)


def test_ods_nested_row_groups_and_covered_cells(tmp_path, use_core_settings):
    use_core_settings(CoreSettings(max_table_cells=6))
    covered = "<table:covered-table-cell/>"
    body = "<table:table-header-rows>" + _row(_TEXT, _TEXT) + "</table:table-header-rows>"
    body += "<table:table-row-group>" + _row(_TEXT, covered) + "</table:table-row-group>"
    frame = read_table(_ods(tmp_path, _table("S", body)), "ods", opts(header=False))["S"]
    assert frame.shape == (2, 2)
    use_core_settings(CoreSettings(max_table_cells=3))
    with pytest.raises(InputTooLargeError, match="4"):
        read_table(_ods(tmp_path, _table("S", body)), "ods", opts())


def test_ods_only_the_chosen_sheet_counts_and_all_sheets_add_up(tmp_path):
    big = '<table:table-cell office:value-type="float" office:value="1" table:number-columns-repeated="60"/>'
    path = _ods(
        tmp_path,
        _table("Big", _row(big, repeated=50)),  # 3000 cells
        _table("Small", _row(_TEXT, _TEXT)),
    )
    assert list(read_table(path, "ods", opts(sheet="Small", header=False))) == ["Small"]
    assert list(read_table(path, "ods", opts(sheet="1", header=False))) == ["Small"]
    with pytest.raises(InputTooLargeError):
        read_table(path, "ods", opts(sheet="Big"))
    with pytest.raises(InputTooLargeError):
        read_table(path, "ods", opts(all_sheets=True))


@pytest.mark.usefixtures("no_calamine")
def test_ods_all_sheets_are_counted_together(tmp_path):
    cell = '<table:table-cell office:value-type="float" office:value="1" table:number-columns-repeated="10"/>'
    path = _ods(
        tmp_path, _table("One", _row(cell, repeated=6)), _table("Two", _row(cell, repeated=6))
    )
    with pytest.raises(InputTooLargeError, match="120"):
        read_table(path, "ods", opts(all_sheets=True))


def test_ods_missing_sheet_is_still_an_option_error(tmp_path):
    path = _ods(tmp_path, _table("S", _row(_TEXT)))
    with pytest.raises(InvalidOptionsError, match="S"):
        read_table(path, "ods", opts(sheet="Nope"))


@pytest.mark.parametrize("kind", ["xlsx", "ods"])
@pytest.mark.usefixtures("no_calamine")
def test_scanned_size_is_capped(tmp_path, monkeypatch, kind):
    path = (
        _xlsx(tmp_path, {"S": {"A1": "x"}})
        if kind == "xlsx"
        else _ods(tmp_path, _table("S", _row(_TEXT)))
    )
    monkeypatch.setattr(extents, "MAX_UNCOMPRESSED_BYTES", 100)
    with pytest.raises(InputTooLargeError, match="uncompressed"):
        read_table(path, kind, opts())


def test_xlsx_without_a_workbook_part_is_invalid_input(tmp_path):
    path = tmp_path / "odd.xlsx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("hello.txt", "x")
    with pytest.raises(InvalidInputError, match=r"Cannot read odd\.xlsx as xlsx"):
        read_table(path, "xlsx", opts())


def test_damaged_workbook_is_invalid_input(tmp_path):
    path = _xlsx(tmp_path, {"S": {"A1": "x"}})
    with zipfile.ZipFile(path) as z:
        info = z.getinfo("xl/worksheets/sheet1.xml")
        start = info.header_offset + 30 + len(info.filename) + len(info.extra)
    data = bytearray(path.read_bytes())
    for position in range(start + 10, start + 30):
        data[position] ^= 0xFF
    path.write_bytes(bytes(data))
    with pytest.raises(InvalidInputError, match=r"Cannot read book\.xlsx as xlsx"):
        read_table(path, "xlsx", opts())
