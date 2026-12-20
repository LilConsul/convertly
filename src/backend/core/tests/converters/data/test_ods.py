import re
import time
import zipfile
from datetime import datetime
from typing import TYPE_CHECKING
from xml.etree import ElementTree as ET

import numpy as np
import pandas as pd
import pytest

from convertly_core.converters.data.ods import write_ods
from convertly_core.errors import ConversionFailedError
from convertly_core.formats import detect_format

if TYPE_CHECKING:
    from pathlib import Path


def _frames() -> dict[str, pd.DataFrame]:
    one = pd.DataFrame(
        {
            "text": ["alpha", "b & <c>", None, "na\u00efve \u2713"],
            "whole": [1, 2, 3, 4],
            "ratio": [0.5, 1.25, np.nan, -3.0],
            "flag": [True, False, True, False],
            "when": pd.to_datetime(
                [
                    "2024-01-02 03:04:05",
                    "2024-02-03 00:00:00",
                    "2025-12-31 23:59:59",
                    "1999-01-01 00:00:00",
                ]
            ),
            "nothing": [np.nan] * 4,
        }
    )
    two = pd.DataFrame({"x": ["one", "two"], "y": [10, 20]})
    return {"One": one, "Two": two}


def test_ods_round_trip(tmp_path):
    sheets = _frames()
    path = tmp_path / "out.ods"

    write_ods(sheets, path, header=True)

    back = pd.read_excel(path, sheet_name=None, engine="calamine")
    assert list(back) == ["One", "Two"]
    for name, frame in sheets.items():
        assert list(back[name].columns) == list(frame.columns)
        pd.testing.assert_frame_equal(back[name], frame, check_dtype=False)


def test_ods_without_header_has_only_data_rows(tmp_path):
    path = tmp_path / "out.ods"

    write_ods({"S": pd.DataFrame({"a": ["p", "q"], "b": [1, 2]})}, path, header=False)

    back = pd.read_excel(path, sheet_name="S", engine="calamine", header=None)
    assert back.values.tolist() == [["p", 1], ["q", 2]]


def test_ods_is_detected(tmp_path):
    path = tmp_path / "out.ods"

    write_ods(_frames(), path, header=True)

    assert detect_format(path) == "ods"


def test_ods_mimetype_is_first_and_stored(tmp_path):
    path = tmp_path / "out.ods"

    write_ods(_frames(), path, header=True)

    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        assert [i.filename for i in infos] == ["mimetype", "META-INF/manifest.xml", "content.xml"]
        assert infos[0].compress_type == zipfile.ZIP_STORED
        assert z.read("mimetype") == b"application/vnd.oasis.opendocument.spreadsheet"
        assert all(i.compress_type == zipfile.ZIP_DEFLATED for i in infos[1:])


def test_ods_empty_sheet(tmp_path):
    path = tmp_path / "out.ods"

    write_ods({"Empty": pd.DataFrame()}, path, header=True)

    assert pd.read_excel(path, sheet_name=None, engine="calamine")["Empty"].empty


def test_ods_control_characters_fail_with_a_convertly_error(tmp_path):
    path = tmp_path / "out.ods"

    with pytest.raises(ConversionFailedError, match="Sheet"):
        write_ods({"Sheet": pd.DataFrame({"a": ["bad\x00text"]})}, path, header=True)


def test_ods_timestamps_keep_their_second(tmp_path):
    path = tmp_path / "out.ods"
    frame = pd.DataFrame({"t": [datetime(2024, 5, 6, 7, 8, 9)]})

    write_ods({"S": frame}, path, header=True)

    back = pd.read_excel(path, sheet_name="S", engine="calamine")
    assert back["t"][0] == pd.Timestamp("2024-05-06 07:08:09")


def test_ods_speed(tmp_path):
    rows = 20_000
    frame = pd.DataFrame(
        {f"c{i}": (np.arange(rows) if i % 2 else [f"v{j}" for j in range(rows)]) for i in range(10)}
    )
    path = tmp_path / "big.ods"

    start = time.perf_counter()
    write_ods({"Big": frame}, path, header=True)
    elapsed = time.perf_counter() - start

    assert frame.size == 200_000
    assert elapsed < 5


_NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
}


def _attr(element: ET.Element, prefix: str, name: str) -> str | None:
    return element.get(f"{{{_NS[prefix]}}}{name}")


def _cells(path: Path, sheet: str = "S") -> list[list[ET.Element]]:
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("content.xml"))
    table = next(
        t for t in root.iterfind(".//table:table", _NS) if _attr(t, "table", "name") == sheet
    )
    return [
        list(row.iterfind("table:table-cell", _NS))
        for row in table.iterfind("table:table-row", _NS)
    ]


def _typed(cell: ET.Element) -> tuple[str | None, str | None]:
    """The cell's value type and its value attribute (the number or the boolean)."""
    value = _attr(cell, "office", "value")
    if value is None:
        value = _attr(cell, "office", "boolean-value")
    return _attr(cell, "office", "value-type"), value


def _paragraph(cell: ET.Element) -> ET.Element:
    paragraph = cell.find("text:p", _NS)
    assert paragraph is not None
    return paragraph


def _decode(paragraph: ET.Element) -> str:
    """The text of a paragraph as ODF reads it, with `text:s`, `text:tab` and `text:line-break`."""
    out = [paragraph.text or ""]
    for child in paragraph:
        match child.tag.rpartition("}")[2]:
            case "s":
                out.append(" " * int(_attr(child, "text", "c") or 1))
            case "tab":
                out.append("\t")
            case "line-break":
                out.append("\n")
            case tag:
                raise AssertionError(tag)
        out.append(child.tail or "")
    return "".join(out)


def _chunks(paragraph: ET.Element) -> list[str]:
    return [paragraph.text or "", *(child.tail or "" for child in paragraph)]


def test_ods_numpy_and_extension_numbers_are_numbers(tmp_path):
    path = tmp_path / "out.ods"
    frame = pd.DataFrame(
        {
            "i": pd.array([1, None, 3, 4], dtype="Int64"),
            "f": pd.array([0.5, None, 1.5, 2.0], dtype="Float32"),
            "b": pd.array([True, None, False, True], dtype="boolean"),
        }
    )

    write_ods({"S": frame}, path, header=False)

    rows = [[_typed(cell) for cell in row] for row in _cells(path)]
    assert rows == [
        [("float", "1"), ("float", "0.5"), ("boolean", "true")],
        [(None, None), (None, None), (None, None)],
        [("float", "3"), ("float", "1.5"), ("boolean", "false")],
        [("float", "4"), ("float", "2.0"), ("boolean", "true")],
    ]
    back = pd.read_excel(path, sheet_name="S", engine="calamine", header=None)
    assert back[0].tolist()[0::2] == [1, 3]
    assert back[1].tolist()[0::2] == [0.5, 1.5]
    assert back[2].tolist()[0::2] == [True, False]


def test_ods_numpy_scalars_in_object_columns_are_numbers(tmp_path):
    path = tmp_path / "out.ods"
    frame = pd.DataFrame(
        {
            "a": pd.Series([np.int64(7), np.float64(1.5), np.float32(2.5)], dtype=object),
            "b": pd.Series([np.bool_(1), np.uint8(3), np.int8(-1)], dtype=object),
        }
    )

    write_ods({"S": frame}, path, header=False)

    rows = [[_typed(cell) for cell in row] for row in _cells(path)]
    assert rows == [
        [("float", "7"), ("boolean", "true")],
        [("float", "1.5"), ("float", "3")],
        [("float", "2.5"), ("float", "-1")],
    ]
    back = pd.read_excel(path, sheet_name="S", engine="calamine", header=None)
    assert back[0].tolist() == [7, 1.5, 2.5]


_WHITESPACE = [
    " leading",
    "trailing ",
    "  both  ",
    "a  b",
    "a     b",
    "a b c",
    "a\tb",
    "\ttabbed\t",
    "a\nb",
    "a\r\nb",
    "line\n\n  indented \n",
    " ",
    "   ",
    "a \tb \n c",
]


@pytest.mark.parametrize("text", _WHITESPACE)
def test_ods_text_whitespace_survives_in_the_xml(tmp_path, text):
    path = tmp_path / "out.ods"

    write_ods({"S": pd.DataFrame({"a": [text]})}, path, header=False)

    paragraph = _paragraph(_cells(path)[0][0])
    # ODF collapses white space in text: only a single space between two other characters is safe
    assert all(re.fullmatch(r"(\S+( \S+)*)?", chunk) for chunk in _chunks(paragraph))
    assert _decode(paragraph) == text.replace("\r\n", "\n")


def test_ods_text_whitespace_round_trips_where_calamine_reads_it(tmp_path):
    path = tmp_path / "out.ods"
    texts = ["a  b", " lead", "trail ", "a\tb", "a\nb", "  "]

    write_ods({"S": pd.DataFrame({"a": texts})}, path, header=False)

    back = pd.read_excel(path, sheet_name="S", engine="calamine", header=None)
    assert back[0].tolist() == texts


def test_ods_lists_and_dicts_do_not_crash_the_writer(tmp_path):
    path = tmp_path / "out.ods"
    frame = pd.DataFrame({"a": pd.Series([[1, 2], {"k": 1}, np.array([1, 2]), None], dtype=object)})

    write_ods({"S": frame}, path, header=False)

    cells = [row[0] for row in _cells(path)]
    assert [_attr(c, "office", "value-type") for c in cells] == ["string", "string", "string", None]
    assert [_decode(_paragraph(c)) for c in cells[:3]] == ["[1, 2]", "{'k': 1}", "[1 2]"]


def test_ods_huge_integers_are_written_as_text(tmp_path):
    path = tmp_path / "out.ods"
    exact = 2**53
    inexact = 2**53 + 1
    numbers = [exact, -exact, inexact, -inexact, 10**400, np.uint64(2**64 - 1)]
    frame = pd.DataFrame({"n": pd.Series(numbers, dtype=object)})

    write_ods({"S": frame}, path, header=False)

    cells = [row[0] for row in _cells(path)]
    assert [_attr(c, "office", "value-type") for c in cells] == ["float"] * 2 + ["string"] * 4
    assert [_attr(c, "office", "value") for c in cells[:2]] == [str(exact), str(-exact)]
    assert [_decode(_paragraph(c)) for c in cells[2:]] == [
        str(inexact),
        str(-inexact),
        str(10**400),
        str(2**64 - 1),
    ]


def test_ods_sheet_name_with_a_control_character_fails_with_a_convertly_error(tmp_path):
    path = tmp_path / "out.ods"

    with pytest.raises(ConversionFailedError, match="sheet name"):
        write_ods({"bad\x00name": pd.DataFrame({"a": [1]})}, path, header=True)


def test_ods_header_with_a_control_character_fails_with_a_convertly_error(tmp_path):
    path = tmp_path / "out.ods"

    with pytest.raises(ConversionFailedError, match="Sheet"):
        write_ods({"Sheet": pd.DataFrame({"bad\x01name": [1]})}, path, header=True)
