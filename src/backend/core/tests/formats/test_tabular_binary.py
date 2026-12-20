import sqlite3
import zipfile

import pytest

from convertly_core.errors import InvalidInputError
from convertly_core.formats import detect_format, normalize_format
from convertly_core.formats.ole import stream_names


def test_detects_ods(tmp_path):
    p = tmp_path / "sheet.bin"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet")
    assert detect_format(p) == "ods"


def test_detects_xls(tmp_path):
    xlwt = pytest.importorskip("xlwt")
    p = tmp_path / "sheet.bin"
    wb = xlwt.Workbook()
    ws = wb.add_sheet("Sheet1")
    ws.write(0, 0, "test")
    wb.save(str(p))
    assert detect_format(p) == "xls"


def test_detects_parquet(tmp_path):
    pd = pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    p = tmp_path / "data.bin"
    df = pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})
    df.to_parquet(p)
    assert detect_format(p) == "parquet"


def test_detects_feather(tmp_path):
    pd = pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    p = tmp_path / "data.bin"
    df = pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})
    df.to_feather(p)
    assert detect_format(p) == "feather"


def test_detects_sqlite(tmp_path):
    p = tmp_path / "database.bin"
    conn = sqlite3.connect(p)
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO users (name) VALUES ('Alice')")
    conn.commit()
    conn.close()
    assert detect_format(p) == "sqlite"


def test_ole_without_workbook_is_not_xls(tmp_path):
    p = tmp_path / "garbage.bin"
    p.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512)
    with pytest.raises(InvalidInputError, match="Cannot tell what kind of file"):
        detect_format(p)


def test_stream_names_xls(tmp_path):
    xlwt = pytest.importorskip("xlwt")
    p = tmp_path / "sheet.xls"
    wb = xlwt.Workbook()
    ws = wb.add_sheet("Sheet1")
    ws.write(0, 0, "test")
    wb.save(str(p))
    names = stream_names(p)
    assert names is not None
    assert "Workbook" in names


def test_stream_names_non_ole(tmp_path):
    p = tmp_path / "plain.txt"
    p.write_text("hello world")
    assert stream_names(p) is None


def test_tabular_binary_normalize():
    assert normalize_format("ods") == "ods"
    assert normalize_format("ODS") == "ods"
    assert normalize_format("xls") == "xls"
    assert normalize_format("XLS") == "xls"
    assert normalize_format("parquet") == "parquet"
    assert normalize_format("feather") == "feather"
    assert normalize_format("arrow") == "feather"
    assert normalize_format("sqlite") == "sqlite"
