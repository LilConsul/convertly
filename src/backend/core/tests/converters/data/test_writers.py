import json
import re
import sqlite3
from contextlib import closing
from dataclasses import replace
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd
import pytest

from convertly_core.converters.data import writers
from convertly_core.converters.data.readers import ReadOptions, read_table
from convertly_core.converters.data.writers import WriteOptions, write_table
from convertly_core.errors import InvalidInputError, InvalidOptionsError

if TYPE_CHECKING:
    from pathlib import Path

HEDGEHOG = "\u0401\u0436\u0438\u043a"  # a hedgehog, with a capital yo
NAME = "\u0438\u043c\u044f"  # name, in Russian
PLACE = "\u043c\u0435\u0441\u0442\u043e"  # place, in Russian

READ = ReadOptions(
    delimiter=None, encoding="utf-8", sheet=None, all_sheets=False, header=True, table=None
)
DEFAULTS = WriteOptions(delimiter=None, header=True, table="data")

TARGETS = [
    "csv",
    "tsv",
    "json",
    "jsonl",
    "xlsx",
    "ods",
    "parquet",
    "feather",
    "html",
    "md",
    "xml",
    "sqlite",
]
READABLE = [target for target in TARGETS if target != "md"]


def opts(**changes: object) -> WriteOptions:
    return replace(DEFAULTS, **changes)


def _plain() -> pd.DataFrame:
    return pd.DataFrame({"name": ["a", HEDGEHOG, "c"], "n": [1, 2, 3], "x": [1.5, 2.5, 3.5]})


def _nullable() -> pd.DataFrame:
    """What the csv reader gives: nullable dtypes with a missing value in each column."""
    return pd.DataFrame(
        {
            "name": pd.array(["a", None, HEDGEHOG], dtype="string"),
            "n": pd.array([1, None, 3], dtype="Int64"),
            "x": pd.array([1.5, None, 3.5], dtype="Float64"),
            "ok": pd.array([True, None, False], dtype="boolean"),
        }
    )


def _write(tmp_path: Path, frame: pd.DataFrame, target: str, **changes: object) -> Path:
    out = tmp_path / f"out.{target}"
    write_table({"data": frame}, target, out, opts(**changes))
    return out


def _back(path: Path, target: str) -> pd.DataFrame:
    return read_table(path, target, READ)["data"]


def _cells(frame: pd.DataFrame) -> list[list[object]]:
    """Rows to compare across formats: a missing value is None, a number or bool a float, else text.

    A spreadsheet or a database may hold True as 1, and pandas reads a bool column with a gap as
    floats.
    """

    def cell(value: object) -> object:
        if pd.isna(value):
            return None
        if isinstance(value, bool | int | float | np.bool_ | np.integer | np.floating):
            return float(value)
        return str(value)

    return [[cell(value) for value in row] for row in frame.itertuples(index=False, name=None)]


@pytest.mark.parametrize("target", READABLE)
def test_write(tmp_path, target):
    frame = _plain()
    back = _back(_write(tmp_path, frame, target), target)
    assert list(back.columns) == list(frame.columns)
    assert _cells(back) == _cells(frame)


@pytest.mark.parametrize("target", READABLE)
def test_write_nullable(tmp_path, target):
    frame = _nullable()
    back = _back(_write(tmp_path, frame, target), target)
    assert list(back.columns) == list(frame.columns)
    assert _cells(back) == _cells(frame)


def test_write_md(tmp_path):
    text = _write(tmp_path, _plain(), "md").read_text(encoding="utf-8")
    assert "| name" in text
    assert HEDGEHOG in text


def test_write_nullable_md(tmp_path):
    text = _write(tmp_path, _nullable(), "md").read_text(encoding="utf-8")
    assert "| name" in text
    assert "<NA>" not in text
    assert "nan" not in text


def _md_rows(text: str) -> list[list[str]]:
    """Each table line split into cells on unescaped pipes, without the outer empty parts."""
    return [re.split(r"(?<!\\)\|", line)[1:-1] for line in text.splitlines()]


def test_md_escapes_pipe_in_cell(tmp_path):
    frame = pd.DataFrame({"name": ["a|b", "c"], "n": [1, 2]})
    text = _write(tmp_path, frame, "md").read_text(encoding="utf-8")
    rows = _md_rows(text)
    assert len(rows) == 4
    assert {len(row) for row in rows} == {2}
    assert "a\\|b" in rows[2][0]


def test_md_turns_line_break_into_br(tmp_path):
    frame = pd.DataFrame({"name": ["x\ny", "p\r\nq", "r\rs"], "n": [1, 2, 3]})
    text = _write(tmp_path, frame, "md").read_text(encoding="utf-8")
    rows = _md_rows(text)
    assert len(text.splitlines()) == 5
    assert {len(row) for row in rows} == {2}
    assert [row[0].strip() for row in rows[2:]] == ["x<br>y", "p<br>q", "r<br>s"]


def test_md_escapes_pipe_and_line_break_in_column_name(tmp_path):
    frame = pd.DataFrame({"p|q": ["a"], "r\ns": ["b"]})
    text = _write(tmp_path, frame, "md").read_text(encoding="utf-8")
    rows = _md_rows(text)
    assert len(rows) == 3
    assert {len(row) for row in rows} == {2}
    assert [cell.strip() for cell in rows[0]] == ["p\\|q", "r<br>s"]


@pytest.mark.parametrize("target", TARGETS)
def test_empty_frame(tmp_path, target):
    frame = pd.DataFrame({"name": pd.array([], dtype="string"), "n": pd.array([], dtype="Int64")})
    out = _write(tmp_path, frame, target)
    assert out.stat().st_size > 0


@pytest.mark.parametrize("target", ["csv", "xlsx", "html", "sqlite", "parquet"])
def test_empty_frame_keeps_columns(tmp_path, target):
    frame = pd.DataFrame({"name": pd.array([], dtype="string"), "n": pd.array([], dtype="Int64")})
    back = _back(_write(tmp_path, frame, target), target)
    assert list(back.columns) == ["name", "n"]
    assert len(back) == 0


def test_empty_jsonl_is_a_blank_line(tmp_path):
    frame = pd.DataFrame({"a": pd.array([], dtype="Int64")})
    assert _write(tmp_path, frame, "jsonl").read_bytes() == b"\n"
    assert len(_back(tmp_path / "out.jsonl", "jsonl")) == 0


def test_nested_values_as_json_text(tmp_path):
    frame = pd.DataFrame({"a": [{"b": 1}, [1, "\u0451"]]})
    text = _write(tmp_path, frame, "csv").read_text(encoding="utf-8")
    assert text.splitlines() == ["a", '"{""b"":1}"', '"[1,""\u0451""]"']


@pytest.mark.parametrize("target", ["xlsx", "ods", "sqlite", "xml", "parquet", "feather", "md"])
def test_nested_values_written_to_every_flat_target(tmp_path, target):
    frame = pd.DataFrame({"a": [{"b": 1}, [1, 2], np.array([3, 4])]})
    assert _write(tmp_path, frame, target).stat().st_size > 0


def test_nested_values_stay_nested_in_json(tmp_path):
    frame = pd.DataFrame({"a": [{"b": 1}, [1, 2]]})
    path = _write(tmp_path, frame, "json")
    assert json.loads(path.read_text(encoding="utf-8")) == [{"a": {"b": 1}}, {"a": [1, 2]}]


def test_csv_is_utf8_without_bom_and_lf(tmp_path):
    data = _write(tmp_path, _plain(), "csv").read_bytes()
    assert data.startswith(b"name,n,x\n")
    assert HEDGEHOG.encode() in data
    assert b"\r" not in data


def test_tsv_uses_tab(tmp_path):
    assert _write(tmp_path, _plain(), "tsv").read_text(encoding="utf-8").startswith("name\tn\tx\n")


def test_delimiter(tmp_path):
    text = _write(tmp_path, _plain(), "csv", delimiter=";").read_text(encoding="utf-8")
    assert text.startswith("name;n;x\n")


@pytest.mark.parametrize("delimiter", ["", "ab", '"', "\n"])
def test_bad_delimiter(tmp_path, delimiter):
    with pytest.raises(InvalidOptionsError) as raised:
        _write(tmp_path, _plain(), "csv", delimiter=delimiter)
    assert raised.value.errors[0]["loc"] == ("delimiter",)


@pytest.mark.parametrize("target", ["csv", "tsv"])
def test_no_header_row(tmp_path, target):
    text = _write(tmp_path, _plain(), target, header=False).read_text(encoding="utf-8")
    assert text.splitlines()[0].startswith("a")


@pytest.mark.parametrize("target", ["xlsx", "ods"])
def test_no_header_row_in_spreadsheet(tmp_path, target):
    back = read_table(
        _write(tmp_path, _plain(), target, header=False), target, replace(READ, header=False)
    )["data"]
    assert back.shape == (3, 3)
    assert back["column_1"].tolist() == ["a", HEDGEHOG, "c"]


def test_json_is_utf8_not_escaped(tmp_path):
    text = _write(tmp_path, _plain(), "json").read_text(encoding="utf-8")
    assert HEDGEHOG in text
    assert text.startswith('[{"name":"a"')


def test_jsonl_is_one_object_per_line(tmp_path):
    lines = _write(tmp_path, _plain(), "jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["n"] for line in lines] == [1, 2, 3]


def test_datetimes_are_iso_in_json(tmp_path):
    frame = pd.DataFrame({"t": pd.to_datetime(["2024-01-02 03:04:05"])})
    text = _write(tmp_path, frame, "json").read_text(encoding="utf-8")
    assert "2024-01-02T03:04:05" in text


def test_xlsx_row_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(writers, "XLSX_MAX_ROWS", 2)
    with pytest.raises(InvalidInputError, match="2"):
        _write(tmp_path, _plain(), "xlsx")


def test_xlsx_row_limit_counts_the_header(tmp_path, monkeypatch):
    monkeypatch.setattr(writers, "XLSX_MAX_ROWS", 3)
    with pytest.raises(InvalidInputError, match="3"):
        _write(tmp_path, _plain(), "xlsx")
    assert _write(tmp_path, _plain(), "xlsx", header=False).stat().st_size > 0


def test_xlsx_column_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(writers, "XLSX_MAX_COLS", 2)
    with pytest.raises(InvalidInputError, match="2"):
        _write(tmp_path, _plain(), "xlsx")


def test_ods_has_no_row_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(writers, "XLSX_MAX_ROWS", 2)
    assert _write(tmp_path, _plain(), "ods").stat().st_size > 0


@pytest.mark.parametrize("target", ["xlsx", "ods"])
def test_tz_aware_to_xlsx(tmp_path, target):
    stamps = pd.to_datetime(
        ["2024-01-02 03:04:05+03:00", None, "2024-01-03 03:04:05+03:00"], utc=True
    )
    frame = pd.DataFrame({"t": stamps.tz_convert("Asia/Tokyo")})
    back = _back(_write(tmp_path, frame, target), target)
    assert back["t"][0] == pd.Timestamp("2024-01-02 00:04:05")
    assert pd.isna(back["t"][1])
    assert back["t"][2] == pd.Timestamp("2024-01-03 00:04:05")
    assert frame["t"].dt.tz is not None  # the caller's frame is not touched


def test_xml_bad_column_names(tmp_path):
    frame = pd.DataFrame({"1st col": [1, 2], "a b": ["x", "y"]})
    back = _back(_write(tmp_path, frame, "xml"), "xml")
    assert list(back.columns) == ["c_1st_col", "a_b"]
    assert back["a_b"].tolist() == ["x", "y"]


def test_xml_names_are_deduped_and_keep_letters(tmp_path):
    frame = pd.DataFrame([[1, 2, 3, 4, 5]], columns=["a b", "a_b", "", NAME, "a<b"])
    back = _back(_write(tmp_path, frame, "xml"), "xml")
    assert list(back.columns) == ["a_b", "a_b_2", "c_", NAME, "a_b_3"]
    assert list(frame.columns) == ["a b", "a_b", "", NAME, "a<b"]


def test_non_text_column_names_are_text(tmp_path):
    frame = pd.DataFrame([[1, 2]], columns=[1, 2])
    assert list(_back(_write(tmp_path, frame, "parquet"), "parquet").columns) == ["1", "2"]
    assert list(_back(_write(tmp_path, frame, "feather"), "feather").columns) == ["1", "2"]


def test_feather_ignores_the_index(tmp_path):
    frame = _plain().iloc[[2, 0]]
    back = _back(_write(tmp_path, frame, "feather"), "feather")
    assert back["n"].tolist() == [3, 1]


def test_sqlite_needs_columns(tmp_path):
    with pytest.raises(InvalidInputError, match="no columns"):
        _write(tmp_path, pd.DataFrame(), "sqlite")


def test_sqlite_table_name(tmp_path):
    out = _write(tmp_path, _plain(), "sqlite", table="people")
    with closing(sqlite3.connect(out)) as conn:
        rows = conn.execute("select count(*) from people").fetchone()
    assert rows == (3,)


@pytest.mark.parametrize("table", ["", " ", "\t\n"])
def test_sqlite_empty_table_name(tmp_path, table):
    with pytest.raises(InvalidOptionsError) as caught:
        _write(tmp_path, _plain(), "sqlite", table=table)
    assert caught.value.errors[0]["loc"] == ("table",)


def _sheets(path: Path) -> list[str]:
    with pd.ExcelFile(path, engine="calamine") as book:
        return [str(name) for name in book.sheet_names]


@pytest.mark.parametrize("target", ["xlsx", "ods"])
def test_every_sheet_is_written(tmp_path, target):
    out = tmp_path / f"out.{target}"
    sheets = {"One": _plain(), "Two": _plain().head(1)}
    write_table(sheets, target, out, DEFAULTS)
    assert _sheets(out) == ["One", "Two"]
    two = read_table(out, target, replace(READ, sheet="Two"))["Two"]
    assert len(two) == 1


@pytest.mark.parametrize("target", ["xlsx", "ods"])
def test_sheet_names_are_made_safe(tmp_path, target):
    out = tmp_path / f"out.{target}"
    names = ["a[1]:*?/\\", "", "A", "a", "x\x01y", "'q'"]
    write_table({name: _plain() for name in names}, target, out, DEFAULTS)
    assert _sheets(out) == ["a1", "Sheet", "A", "a-2", "xy", "q"]


def test_xlsx_sheet_names_are_cut_and_stay_unique(tmp_path):
    out = tmp_path / "out.xlsx"
    names = ["n" * 40, "N" * 35, "n" * 31, "n" * 31 + "-2"]
    write_table({name: _plain() for name in names}, "xlsx", out, DEFAULTS)
    cut = _sheets(out)
    assert cut == ["n" * 31, "N" * 29 + "-2", "n" * 29 + "-3", "n" * 29 + "-4"]
    assert len({name.lower() for name in cut}) == 4


def test_ods_sheet_names_are_not_cut(tmp_path):
    out = tmp_path / "out.ods"
    write_table({"n" * 40: _plain()}, "ods", out, DEFAULTS)
    assert _sheets(out) == ["n" * 40]


@pytest.mark.parametrize("target", [t for t in TARGETS if t not in {"xlsx", "ods"}])
def test_one_table_only(tmp_path, target):
    sheets = {"One": _plain(), "Two": _plain()}
    with pytest.raises(ValueError, match="one table"):
        write_table(sheets, target, tmp_path / "out", DEFAULTS)


FORMULA_LIKE = ["=1+2", "=== note ===", '=HYPERLINK("http://evil","x")', "=", "plain"]


@pytest.mark.parametrize("header", [True, False])
def test_xlsx_text_that_looks_like_a_formula_stays_text(tmp_path, header):
    from openpyxl import load_workbook

    frame = pd.DataFrame({"a": FORMULA_LIKE, "n": range(5)})
    out = _write(tmp_path, frame, "xlsx", header=header)
    sheet = load_workbook(out).active
    first = 2 if header else 1
    assert [sheet.cell(row=first + i, column=1).value for i in range(5)] == FORMULA_LIKE
    assert {sheet.cell(row=first + i, column=1).data_type for i in range(5)} == {"s"}
    back = read_table(out, "xlsx", replace(READ, header=header))["data"]
    assert back.iloc[:, 0].tolist() == FORMULA_LIKE


def test_xlsx_column_name_that_looks_like_a_formula_stays_text(tmp_path):
    frame = pd.DataFrame({"=1+2": [1], "b": [2]})
    assert list(_back(_write(tmp_path, frame, "xlsx"), "xlsx").columns) == ["=1+2", "b"]


def test_xlsx_formula_text_in_a_string_column_and_among_other_values(tmp_path):
    frame = pd.DataFrame(
        {
            "s": pd.array(["=a", None, "b"], dtype="string"),
            "m": pd.Series(["=x", 5, None], dtype=object),
        }
    )
    back = _back(_write(tmp_path, frame, "xlsx"), "xlsx")
    assert back["s"].tolist()[0] == "=a"
    assert back["m"].tolist()[0] == "=x"


def test_html_nullable_missing_is_blank_not_na_text(tmp_path):
    text = _write(tmp_path, _nullable(), "html").read_text(encoding="utf-8")
    assert "NA" not in text
    assert "None" not in text


@pytest.mark.parametrize(
    ("name", "element"),
    [
        ("\u00b5g", "c__g"),  # a micro sign is a letter, but no XML name character
        ("\u00b5g/L", "c__g_L"),
        ("a\u00aa", "a_"),  # a feminine ordinal indicator likewise
        ("x\u00ba", "x_"),
        ("\u00b5", "c__"),
        ("a\u00b7b", "a\u00b7b"),  # a middle dot is a name character, but not a first one
        ("\u00b7a", "c_\u00b7a"),
        ("\u2070x", "\u2070x"),  # in a range that XML names take
        ("\u0451\u0436", "\u0451\u0436"),
    ],
)
def test_xml_names_are_valid_xml_names(tmp_path, name, element):
    frame = pd.DataFrame({name: [1], "other": [2]})
    out = _write(tmp_path, frame, "xml")
    assert f"<{element}>1</{element}>" in out.read_text(encoding="utf-8")
    assert list(_back(out, "xml").columns) == [element, "other"]


def test_md_escapes_a_backslash_before_a_pipe(tmp_path):
    frame = pd.DataFrame({"name": ["a\\|b", "c\\d", "e\\"], "n": [1, 2, 3]})
    text = _write(tmp_path, frame, "md").read_text(encoding="utf-8")
    rows = _md_rows(text)
    assert len(rows) == 5
    assert {len(row) for row in rows} == {2}
    assert [row[0].strip() for row in rows[2:]] == ["a\\\\\\|b", "c\\\\d", "e\\\\"]


@pytest.mark.parametrize("target", ["parquet", "feather"])
def test_mixed_types_in_a_column_become_text(tmp_path: Path, target: str) -> None:
    frame = pd.DataFrame({"a": [1, "x", None]})
    out = tmp_path / f"out.{target}"
    write_table(
        {"data": frame}, target, out, WriteOptions(delimiter=None, header=True, table="data")
    )
    back = pd.read_parquet(out) if target == "parquet" else pd.read_feather(out)
    assert back["a"].tolist()[:2] == ["1", "x"]
    assert pd.isna(back["a"].tolist()[2])


def test_sqlite_columns_equal_but_for_case_are_told_apart(tmp_path: Path) -> None:
    out = tmp_path / "out.sqlite"
    frame = pd.DataFrame([[1, 2]], columns=["Name", "name"])
    write_table(
        {"data": frame}, "sqlite", out, WriteOptions(delimiter=None, header=True, table="data")
    )
    with closing(sqlite3.connect(out)) as conn:  # a bare `with` commits but never closes
        columns = [row[1] for row in conn.execute('pragma table_info("data")')]
    assert columns == ["Name", "name_2"]


@pytest.mark.parametrize("target", ["xlsx", "ods", "xml"])
@pytest.mark.parametrize("where", ["cell", "column"])
def test_control_character_is_invalid_input(tmp_path: Path, target: str, where: str) -> None:
    frame = pd.DataFrame({"a": ["x\x01y"]}) if where == "cell" else pd.DataFrame({"a\x01": ["x"]})
    with pytest.raises(InvalidInputError, match="control character"):
        write_table(
            {"data": frame},
            target,
            tmp_path / f"out.{target}",
            WriteOptions(delimiter=None, header=True, table="data"),
        )
