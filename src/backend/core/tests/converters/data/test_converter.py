import json
import zipfile
from typing import TYPE_CHECKING

import pandas as pd
import pytest

from convertly_core.converters.data.ods import write_ods
from convertly_core.engine.conversion import convert
from convertly_core.errors import InvalidOptionsError, UnsupportedConversionError
from convertly_core.framework import registry

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

NAME = "\u0438\u043c\u044f"  # name, in Russian
HEDGEHOG = "\u0401\u0436\u0438\u043a"  # a hedgehog, with a capital yo


@pytest.fixture
def run(tmp_path: Path) -> Callable[..., Path]:
    """Convert `src` to `target` into a folder of its own and return the result's path."""
    count = 0

    def _run(src: Path, target: str, options: dict[str, object] | None = None, **kwargs) -> Path:
        nonlocal count
        count += 1
        return convert(src, target, options, out_dir=tmp_path / f"out{count}", **kwargs).output

    return _run


def _two_sheets(path: Path) -> Path:
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame({"x": ["one"], "y": [1]}).to_excel(writer, sheet_name="One", index=False)
        pd.DataFrame({"x": ["two"], "y": [2]}).to_excel(writer, sheet_name="Two", index=False)
    return path


def test_round_trip_csv_xlsx_parquet_csv(tmp_path, run):
    src = tmp_path / "table.csv"
    src.write_text(
        f"{NAME},n,ratio,flag\n{HEDGEHOG},1,0.5,true\nb,2,1.25,false\n", encoding="utf-8"
    )
    xlsx = run(src, "xlsx")
    parquet = run(xlsx, "parquet")
    back = run(parquet, "csv")
    pd.testing.assert_frame_equal(pd.read_csv(back), pd.read_csv(src))


def test_all_sheets_to_csv_zips(tmp_path, run):
    result = run(_two_sheets(tmp_path / "book.xlsx"), "csv", {"all_sheets": True})
    assert result.suffix == ".zip"
    with zipfile.ZipFile(result) as z:
        assert sorted(z.namelist()) == ["One.csv", "Two.csv"]
        assert z.read("Two.csv").decode().split() == ["x,y", "two,2"]


def test_all_sheets_xlsx_to_ods_one_workbook(tmp_path, run):
    result = run(_two_sheets(tmp_path / "book.xlsx"), "ods", {"all_sheets": True})
    assert result.suffix == ".ods"
    with pd.ExcelFile(result, engine="calamine") as book:
        assert book.sheet_names == ["One", "Two"]


def test_sheet_names_made_safe(tmp_path, run):
    book = tmp_path / "book.ods"
    frame = pd.DataFrame({"x": [1]})
    write_ods({"a/b": frame, "a:b": frame}, book, header=True)
    result = run(book, "csv", {"all_sheets": True})
    with zipfile.ZipFile(result) as z:
        assert sorted(z.namelist()) == ["a_b-2.csv", "a_b.csv"]


def test_cp1251_csv_to_json(tmp_path, run):
    src = tmp_path / "table.csv"
    src.write_bytes(f"{NAME},n\n{HEDGEHOG},1\n".encode("cp1251"))
    result = run(src, "json", {"encoding": "cp1251"})
    assert json.loads(result.read_text(encoding="utf-8")) == [{NAME: HEDGEHOG, "n": 1}]


def test_delimiter_rejected_for_xlsx_target(tmp_path, run):
    src = tmp_path / "table.csv"
    src.write_text("a;b\n1;2\n", encoding="utf-8")
    with pytest.raises(InvalidOptionsError) as caught:
        run(src, "xlsx", {"delimiter": ";"})
    assert [error["loc"] for error in caught.value.errors] == [("delimiter",)]


def test_delimiter_written_to_csv(tmp_path, run):
    src = tmp_path / "table.json"
    src.write_text('[{"a": 1, "b": 2}]', encoding="utf-8")
    assert run(src, "csv", {"delimiter": ";"}).read_text(encoding="utf-8").split() == ["a;b", "1;2"]


def test_catalog_lists_pairs():
    assert registry.find("csv", "md").name == "data"
    assert registry.find("xls", "csv").name == "data"
    with pytest.raises(UnsupportedConversionError):
        registry.find("csv", "xls")


def test_skipped_pairs():
    with pytest.raises(UnsupportedConversionError):
        registry.find("csv", "csv")
    assert registry.find("json", "xml").name == "structured"
    assert registry.find("xml", "json").name == "structured"
    assert registry.find("csv", "xml").name == "data"
    assert registry.find("webp", "webp").name != "data"


def test_source_from_context(tmp_path, run):
    src = tmp_path / "stored"  # a stored file has no extension to tell tsv from csv by
    src.write_text("a\tb\n1\t2\n", encoding="utf-8")
    result = run(src, "csv", source_format="tsv")
    assert result.read_text(encoding="utf-8").split() == ["a,b", "1,2"]
