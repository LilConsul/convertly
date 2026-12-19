import codecs
import json
import sqlite3
from dataclasses import replace
from typing import TYPE_CHECKING

import pandas as pd
import pytest

from convertly_core.converters.data import sqlite
from convertly_core.converters.data.readers import ReadOptions, check_cells, read_table
from convertly_core.core_settings import CoreSettings
from convertly_core.errors import InputTooLargeError, InvalidInputError, InvalidOptionsError

if TYPE_CHECKING:
    from pathlib import Path

NAME = "\u0438\u043c\u044f"  # name, in Russian
HEDGEHOG = "\u0401\u0436\u0438\u043a"  # a hedgehog, with a capital yo

DEFAULTS = ReadOptions(
    delimiter=None, encoding="utf-8", sheet=None, all_sheets=False, header=True, table=None
)


def opts(**changes: object) -> ReadOptions:
    return replace(DEFAULTS, **changes)


def _bytes(tmp_path: Path, data: bytes, name: str = "in") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _workbook(tmp_path: Path) -> Path:
    path = tmp_path / "book"  # a stored file has no extension
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame({"x": ["one"], "y": [1]}).to_excel(writer, sheet_name="One", index=False)
        pd.DataFrame({"x": ["two"], "y": [2]}).to_excel(writer, sheet_name="Two", index=False)
    return path


def _sqlite(tmp_path: Path, *statements: str) -> Path:
    path = tmp_path / "db"
    with sqlite3.connect(path) as conn:
        for statement in statements:
            conn.execute(statement)
    conn.close()
    return path


def test_cp1251_csv(tmp_path):
    path = _bytes(tmp_path, f"{NAME},n\n{HEDGEHOG},1\n".encode("cp1251"))
    frame = read_table(path, "csv", opts(encoding="cp1251"))["data"]
    assert list(frame.columns) == [NAME, "n"]
    assert frame[NAME][0] == HEDGEHOG


def test_bom_wins_over_encoding(tmp_path):
    path = _bytes(tmp_path, codecs.BOM_UTF8 + f"{NAME},n\n{HEDGEHOG},1\n".encode())
    frame = read_table(path, "csv", opts(encoding="cp1251"))["data"]
    assert frame.columns[0] == NAME
    assert frame[NAME][0] == HEDGEHOG


def test_utf16_bom_wins_over_encoding(tmp_path):
    path = _bytes(tmp_path, codecs.BOM_UTF16_LE + f"{NAME},n\n{HEDGEHOG},1\n".encode("utf-16-le"))
    frame = read_table(path, "csv", opts(encoding="cp1251"))["data"]
    assert list(frame.columns) == [NAME, "n"]


@pytest.mark.parametrize("encoding", ["no-such-codec", "rot13"])
def test_unknown_encoding(tmp_path, encoding):
    path = _bytes(tmp_path, b"a,b\n1,2\n")
    with pytest.raises(InvalidOptionsError) as raised:
        read_table(path, "csv", opts(encoding=encoding))
    assert raised.value.errors[0]["loc"] == ("encoding",)


def test_header_false(tmp_path):
    path = _bytes(tmp_path, b"a,b\n1,2\n")
    frame = read_table(path, "csv", opts(header=False))["data"]
    assert list(frame.columns) == ["column_1", "column_2"]
    assert frame.iloc[0].tolist() == ["a", "b"]
    assert len(frame) == 2


@pytest.mark.parametrize(
    ("source", "text", "delimiter"),
    [
        ("csv", "a;b\n1;2\n", ";"),
        ("csv", "a|b\n1|2\n", None),
        ("csv", "a;b\n1;2\n", None),
        ("csv", "a b\n1 2\n", ","),
        ("tsv", "a\tb\n1\t2\n", None),
        ("csv", "a\tb\n1\t2\n", None),
    ],
)
def test_delimiters(tmp_path, source, text, delimiter):
    frame = read_table(_bytes(tmp_path, text.encode()), source, opts(delimiter=delimiter))["data"]
    if delimiter == ",":  # one column named "a b"
        assert list(frame.columns) == ["a b"]
    else:
        assert list(frame.columns) == ["a", "b"]
        assert frame.iloc[0].tolist() == [1, 2]


def test_single_column_csv_falls_back_to_comma(tmp_path):
    frame = read_table(_bytes(tmp_path, b"a\n1\n2\n"), "csv", opts())["data"]
    assert frame["a"].tolist() == [1, 2]


def test_empty_csv_is_invalid_input(tmp_path):
    with pytest.raises(InvalidInputError, match="Cannot read in as csv"):
        read_table(_bytes(tmp_path, b""), "csv", opts())


@pytest.mark.parametrize("text", ['{"a": {"b": 1}}', "[1, 2]", '[{"a": 1}, 2]', '"text"'])
def test_json_not_records(tmp_path, text):
    with pytest.raises(InvalidInputError, match="list of records"):
        read_table(_bytes(tmp_path, text.encode()), "json", opts())


def test_jsonl_line_not_a_record(tmp_path):
    with pytest.raises(InvalidInputError, match="must be a JSON object"):
        read_table(_bytes(tmp_path, b'{"a": 1}\n[1]\n'), "jsonl", opts())


def test_json_deeply_nested_is_invalid_input(tmp_path):
    with pytest.raises(InvalidInputError):
        read_table(_bytes(tmp_path, b"[" * 100_000), "json", opts())


def test_json_records_keep_nested_values(tmp_path):
    text = json.dumps([{"a": 1, "b": {"c": 2}}, {"a": 3}])
    frame = read_table(_bytes(tmp_path, text.encode()), "json", opts())["data"]
    assert list(frame.columns) == ["a", "b"]
    assert frame["b"][0] == {"c": 2}


def test_jsonl_skips_blank_lines(tmp_path):
    path = _bytes(tmp_path, b'{"a": 1}\r\n\r\n{"a": 2}\n')
    assert read_table(path, "jsonl", opts())["data"]["a"].tolist() == [1, 2]


def test_sheet_by_name_index_missing(tmp_path):
    path = _workbook(tmp_path)
    assert read_table(path, "xlsx", opts())["One"]["x"][0] == "one"
    assert list(read_table(path, "xlsx", opts(sheet="Two"))) == ["Two"]
    by_index = read_table(path, "xlsx", opts(sheet="1"))
    assert list(by_index) == ["Two"]
    assert by_index["Two"]["y"][0] == 2
    for missing in ("Nope", "5"):
        with pytest.raises(InvalidOptionsError, match="One, Two") as raised:
            read_table(path, "xlsx", opts(sheet=missing))
        assert raised.value.errors[0]["loc"] == ("sheet",)


def test_all_sheets(tmp_path):
    sheets = read_table(_workbook(tmp_path), "xlsx", opts(all_sheets=True, sheet="Two"))
    assert list(sheets) == ["One", "Two"]
    assert sheets["Two"]["y"].tolist() == [2]


def test_spreadsheet_header_false(tmp_path):
    frame = read_table(_workbook(tmp_path), "xlsx", opts(header=False))["One"]
    assert list(frame.columns) == ["column_1", "column_2"]
    assert frame.iloc[0].tolist() == ["x", "y"]


def test_xls_read(tmp_path):
    import xlwt

    book = xlwt.Workbook()
    sheet = book.add_sheet("Old")
    for column, value in enumerate(["a", "b"]):
        sheet.write(0, column, value)
    sheet.write(1, 0, "x")
    sheet.write(1, 1, 7)
    path = tmp_path / "old"
    book.save(str(path))
    frame = read_table(path, "xls", opts())["Old"]
    assert list(frame.columns) == ["a", "b"]
    assert frame["b"][0] == 7


def test_ods_read(tmp_path):
    from convertly_core.converters.data.ods import write_ods

    path = tmp_path / "sheet"
    write_ods({"S": pd.DataFrame({"a": ["x"], "b": [1]})}, path, header=True)
    frame = read_table(path, "ods", opts())["S"]
    assert frame["a"][0] == "x"


def test_sqlite_view_only(tmp_path):
    path = _sqlite(
        tmp_path,
        "create table t (a)",
        "create view v as select a from t",
        "drop table t",
    )
    with pytest.raises(InvalidInputError, match="no tables"):
        read_table(path, "sqlite", opts())


def test_sqlite_several_tables_needs_table(tmp_path):
    path = _sqlite(tmp_path, "create table t1 (a)", "create table t2 (a)")
    with pytest.raises(InvalidInputError, match="t1, t2"):
        read_table(path, "sqlite", opts())


def test_sqlite_table_option(tmp_path):
    path = _sqlite(
        tmp_path,
        "create table t1 (a)",
        'create table "odd ""name" (a, b)',
        "insert into t1 values (1)",
        'insert into "odd ""name" values (\'x\', 2)',
    )
    frame = read_table(path, "sqlite", opts(table='odd "name'))["data"]
    assert list(frame.columns) == ["a", "b"]
    assert frame.iloc[0].tolist() == ["x", 2]
    with pytest.raises(InvalidOptionsError, match="odd") as raised:
        read_table(path, "sqlite", opts(table="nope"))
    assert raised.value.errors[0]["loc"] == ("table",)


def test_sqlite_single_table(tmp_path):
    path = _sqlite(tmp_path, "create table t (a)", "insert into t values (1), (2)")
    assert read_table(path, "sqlite", opts())["data"]["a"].tolist() == [1, 2]


def test_sqlite_is_read_only_and_defensive(tmp_path):
    path = _sqlite(tmp_path, "create table t (a)")
    before = path.read_bytes()
    conn = sqlite.open_readonly(path)
    try:
        assert sqlite.table_names(conn) == ["t"]
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("create table x (a)")
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("insert into t values (1)")
        conn.execute("pragma writable_schema = on")
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("update sqlite_master set name = 'u'")
    finally:
        conn.close()
    assert path.read_bytes() == before


def test_sqlite_schema_is_not_trusted(tmp_path):
    path = _sqlite(tmp_path, "create table t (a)")
    conn = sqlite.open_readonly(path)
    try:
        assert conn.getconfig(sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA) is False
        assert conn.getconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE) is True
    finally:
        conn.close()


def test_cell_limit_parquet_before_read(tmp_path, monkeypatch, use_core_settings):
    path = tmp_path / "table"
    pd.DataFrame({"a": [1, 2, 3], "b": [4, 5, 6]}).to_parquet(path)
    use_core_settings(CoreSettings(max_table_cells=5))

    def fail(*_args, **_kwargs):
        raise AssertionError("read_parquet must not be called")

    monkeypatch.setattr(pd, "read_parquet", fail)
    with pytest.raises(InputTooLargeError):
        read_table(path, "parquet", opts())


def test_cell_limit_feather_before_read(tmp_path, monkeypatch, use_core_settings):
    path = tmp_path / "table"
    pd.DataFrame({"a": [1, 2, 3], "b": [4, 5, 6]}).to_feather(path)
    use_core_settings(CoreSettings(max_table_cells=5))

    def fail(*_args, **_kwargs):
        raise AssertionError("read_feather must not be called")

    monkeypatch.setattr(pd, "read_feather", fail)
    with pytest.raises(InputTooLargeError):
        read_table(path, "feather", opts())


def test_cell_limit_sqlite_before_read(tmp_path, monkeypatch, use_core_settings):
    path = _sqlite(tmp_path, "create table t (a, b)", "insert into t values (1, 2), (3, 4), (5, 6)")
    use_core_settings(CoreSettings(max_table_cells=5))

    def fail(*_args, **_kwargs):
        raise AssertionError("read_sql_query must not be called")

    monkeypatch.setattr(pd, "read_sql_query", fail)
    with pytest.raises(InputTooLargeError):
        read_table(path, "sqlite", opts())


def test_cell_limit_csv_after_read(tmp_path, use_core_settings):
    use_core_settings(CoreSettings(max_table_cells=5))
    with pytest.raises(InputTooLargeError):
        read_table(_bytes(tmp_path, b"a,b\n1,2\n3,4\n5,6\n"), "csv", opts())
    read_table(_bytes(tmp_path, b"a,b\n1,2\n3,4\n"), "csv", opts())


def test_check_cells(use_core_settings):
    use_core_settings(CoreSettings(max_table_cells=5))
    check_cells(5)
    with pytest.raises(InputTooLargeError):
        check_cells(6)


def test_xml_xxe_blocked(tmp_path):
    secret = tmp_path / "secret.xml"
    secret.write_text("<s>TOPSECRET</s>")
    text = (
        '<?xml version="1.0"?>\n'
        f'<!DOCTYPE r [<!ENTITY x SYSTEM "{secret.as_uri()}">]>\n'
        "<r><row><a>&x;</a><b>1</b></row></r>"
    )
    try:
        frames = read_table(_bytes(tmp_path, text.encode()), "xml", opts())
    except InvalidInputError:
        return
    assert "TOPSECRET" not in repr(frames)


def test_xml_rows(tmp_path):
    text = "<r><row><a>x</a><b>1</b></row><row><a>y</a><b>2</b></row></r>"
    frame = read_table(_bytes(tmp_path, text.encode()), "xml", opts())["data"]
    assert frame["a"].tolist() == ["x", "y"]
    assert frame["b"].tolist() == [1, 2]


def test_html_first_table(tmp_path):
    text = (
        "<html><body><table><tr><th>a</th></tr><tr><td>1</td></tr></table>"
        "<table><tr><th>z</th></tr><tr><td>9</td></tr></table></body></html>"
    )
    frame = read_table(_bytes(tmp_path, text.encode()), "html", opts())["data"]
    assert list(frame.columns) == ["a"]
    assert frame["a"].tolist() == [1]


def test_html_no_table(tmp_path):
    with pytest.raises(InvalidInputError):
        read_table(_bytes(tmp_path, b"<html><body><p>none</p></body></html>"), "html", opts())


@pytest.mark.parametrize("source", ["parquet", "feather"])
def test_arrow_formats(tmp_path, source):
    path = tmp_path / "table"
    frame = pd.DataFrame({"a": [1, 2], "b": ["x", "y"]})
    getattr(frame, f"to_{source}")(path)
    assert read_table(path, source, opts())["data"].equals(frame)


@pytest.mark.parametrize(
    "source", ["csv", "tsv", "json", "jsonl", "xlsx", "xls", "ods", "parquet", "feather"]
)
def test_garbage_is_invalid_input(tmp_path, source):
    path = _bytes(tmp_path, b"\x00\x01\x02 not a table \xff\xfe" * 20)
    with pytest.raises(InvalidInputError, match=f"Cannot read in as {source}"):
        read_table(path, source, opts())


@pytest.mark.parametrize("source", ["sqlite", "xml"])
def test_garbage_binary_is_invalid_input(tmp_path, source):
    path = _bytes(tmp_path, b"\x00\x01\x02 not a database \xff\xfe" * 20)
    with pytest.raises(InvalidInputError, match=f"Cannot read in as {source}"):
        read_table(path, source, opts())
