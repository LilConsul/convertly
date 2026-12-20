import pytest

from convertly_core.errors import InvalidInputError
from convertly_core.formats import detect_format, normalize_format
from convertly_core.formats.base import FORMATS, TextFormat


def test_cp1251_csv_detected(tmp_path):
    p = tmp_path / "a.csv"
    p.write_bytes("имя;n\nЁжик;1\n".encode("cp1251"))
    assert detect_format(p) == "csv"


def test_jsonl_detected(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text('{"a":1}\n{"a":2}\n')
    assert detect_format(p) == "jsonl"


def test_ndjson_extension_detected(tmp_path):
    p = tmp_path / "a.ndjson"
    p.write_text('{"a":1}\n{"b":2}\n')
    assert detect_format(p) == "jsonl"


def test_jsonl_allows_raw_unicode_line_separators_in_strings(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text('{"a":"x\u2028y"}\n{"a":"p\u2029q\u0085r"}\r\n', encoding="utf-8", newline="")
    assert detect_format(p) == "jsonl"


def test_jsonl_rejects_non_object_line(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text("[1]\n")
    with pytest.raises(InvalidInputError):
        detect_format(p)


def test_jsonl_rejects_invalid_json(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text('{"a": 1\n')
    with pytest.raises(InvalidInputError):
        detect_format(p)


def test_tsv_name():
    assert normalize_format("TSV") == "tsv"
    assert normalize_format("ndjson") == "jsonl"
    assert normalize_format("jsonl") == "jsonl"


def test_tsv_detected(tmp_path):
    p = tmp_path / "a.tsv"
    p.write_text("a\tb\n1\t2\n")
    assert detect_format(p) == "tsv"

    tab = tmp_path / "b.tab"
    tab.write_bytes("имя\tn\nЁжик\t1\n".encode("cp1251"))
    assert detect_format(tab) == "tsv"


def test_legacy_encodings_flags():
    csv_fmt = FORMATS["csv"]
    assert issubclass(csv_fmt, TextFormat)
    assert csv_fmt.legacy_encodings
    tsv_fmt = FORMATS["tsv"]
    assert issubclass(tsv_fmt, TextFormat)
    assert tsv_fmt.legacy_encodings
    json_fmt = FORMATS["json"]
    assert issubclass(json_fmt, TextFormat)
    assert not json_fmt.legacy_encodings
    jsonl_fmt = FORMATS["jsonl"]
    assert issubclass(jsonl_fmt, TextFormat)
    assert not jsonl_fmt.legacy_encodings
