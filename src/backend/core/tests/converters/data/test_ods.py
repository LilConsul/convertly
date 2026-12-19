import time
import zipfile
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from convertly_core.converters.data.ods import write_ods
from convertly_core.errors import ConversionFailedError
from convertly_core.formats import detect_format


def _frames() -> dict[str, pd.DataFrame]:
    one = pd.DataFrame(
        {
            "text": ["alpha", "b & <c>", None, "naïve ✓"],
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
