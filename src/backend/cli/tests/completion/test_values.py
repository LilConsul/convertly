import shutil
import time

from click.testing import CliRunner

from cli.tests.conftest import complete
from convertly_cli.app import cli
from convertly_core.formats import CATEGORIES
from convertly_core.framework import registry
from convertly_core.framework.catalog import format_names, targets_for


def _values(line, shell="bash"):
    return {v for _, v in complete(line, shell)}


def _all_targets():
    return {t for cls in registry.classes() for t in cls.targets}


def _png_targets():
    return {t.format for t in targets_for("png") if t.available}


def test_first_argument_offers_commands_and_files(png, monkeypatch):
    monkeypatch.chdir(png.parent)
    items = complete("convertly ")
    assert ("plain", "formats") in items
    assert ("plain", "convert") in items
    assert ("file", "") in items


def test_first_argument_option_offers_no_files():
    assert all(t != "file" for t, _ in complete("convertly --"))


def test_to_is_filtered_by_the_file(png, monkeypatch):
    monkeypatch.chdir(png.parent)
    values = _values("convertly photo.png -t ")
    assert values == _png_targets()
    assert "html" not in values  # the md converter's target


def test_to_after_explicit_convert_and_long_flag(png, monkeypatch):
    monkeypatch.chdir(png.parent)
    values = _values("convertly convert photo.png --to j")
    assert "jpg" in values
    assert all(v.startswith("j") for v in values)


def test_to_without_file_offers_every_target():
    values = _values("convertly -t ")
    assert values == _all_targets()
    assert {"pdf", "jpg"} <= values


def test_to_with_undetectable_file_offers_all_targets(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.png").write_bytes(b"")
    (tmp_path / "d").mkdir()
    for line in ("convertly x.png -t ", "convertly d -t ", "convertly missing.png -t "):
        assert _values(line) == _all_targets(), line


def test_to_with_quoted_file_with_space(png, monkeypatch):
    shutil.copy(png, png.parent / "my photo.png")
    monkeypatch.chdir(png.parent)
    assert _values('convertly "my photo.png" -t ') == _png_targets()


def test_converter_options_after_to(png, monkeypatch):
    monkeypatch.chdir(png.parent)
    assert ("plain", "--quality") in complete("convertly photo.png -t jpg --q")


def test_formats_query_offers_names_categories_converters_and_files():
    items = complete("convertly formats ")
    values = {v for _, v in items}
    assert set(format_names()) <= values
    assert set(CATEGORIES) <= values
    assert {cls.name for cls in registry.classes()} <= values
    assert ("file", "") in items


def test_formats_query_filters_by_prefix():
    values = _values("convertly formats im")
    assert "image" in values
    assert all(v.startswith("im") for v in values if v)


def test_formats_flags():
    assert _values("convertly formats --from ") == set(format_names())
    assert _values("convertly formats --to ") == set(format_names())
    assert _values("convertly formats --group ") == set(CATEGORIES)
    assert _values("convertly formats --converter ") == {c.name for c in registry.classes()}


def test_error_in_callback_gives_no_items(png, monkeypatch):
    from convertly_cli.completion import values

    def boom(_source):
        raise RuntimeError("boom")

    monkeypatch.setattr(values, "targets_for", boom)
    monkeypatch.chdir(png.parent)
    env = {
        "_CONVERTLY_COMPLETE": "bash_complete",
        "COMP_WORDS": "convertly photo.png -t ",
        "COMP_CWORD": "3",
    }
    r = CliRunner().invoke(cli, [], prog_name="convertly", env=env)
    assert r.output.strip() == ""
    assert r.exception is None or isinstance(r.exception, SystemExit)


def test_to_completion_is_fast(png, monkeypatch):
    monkeypatch.chdir(png.parent)
    complete("convertly photo.png -t ")  # warm-up: imports and the registry
    start = time.perf_counter()
    complete("convertly photo.png -t ")
    assert time.perf_counter() - start < 1.5


def test_to_on_a_huge_invalid_text_file_is_quiet_and_quick(tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.chdir(tmp_path)
    (tmp_path / "deep.json").write_text("[" * 100_000)

    def no_full_read(_self):
        raise AssertionError("completion must read only the head of the file")

    monkeypatch.setattr(Path, "read_bytes", no_full_read)
    env = {
        "_CONVERTLY_COMPLETE": "bash_complete",
        "COMP_WORDS": "convertly deep.json -t ",
        "COMP_CWORD": "3",
    }
    r = CliRunner().invoke(cli, [], prog_name="convertly", env=env)
    assert r.exception is None or isinstance(r.exception, SystemExit), r.exception
    assert {line.split(",")[1] for line in r.stdout.splitlines()} >= {"html", "pdf", "yaml"}
    assert r.stderr == ""


def test_any_error_while_detecting_gives_all_targets(png, monkeypatch):
    from convertly_cli.common import detection

    def boom(*_args, **_kwargs):
        raise RecursionError("deep")

    monkeypatch.setattr(detection, "detect_format", boom)
    monkeypatch.chdir(png.parent)
    assert _values("convertly photo.png -t ") == _all_targets()
