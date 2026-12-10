import shutil

from click.testing import CliRunner

from cli.tests.conftest import complete
from convertly_cli.main import cli
from convertly_core.framework.catalog import targets_for


def _png_targets():
    return {t.format for t in targets_for("png") if t.available}


def _raw(line):
    env = {"_CONVERTLY_COMPLETE": "powershell_complete", "COMP_WORDS": line}
    return CliRunner().invoke(cli, [], prog_name="convertly", env=env).stdout.splitlines()


def test_powershell_completes_to(png, monkeypatch):
    monkeypatch.chdir(png.parent)
    items = complete("convertly photo.png -t ", shell="powershell")
    assert {v for _, v in items} == _png_targets()
    assert all(t == "plain" for t, _ in items)


def test_powershell_help_is_the_converter(png, monkeypatch):
    monkeypatch.chdir(png.parent)
    converters = {t.format: t.converter for t in targets_for("png")}
    rows = _raw("convertly photo.png -t ")
    assert rows
    for row in rows:
        _type, value, help_ = row.split("\t")
        assert help_ == converters[value]


def test_powershell_partial_word(png, monkeypatch):
    monkeypatch.chdir(png.parent)
    values = {v for _, v in complete("convertly photo.png -t j", shell="powershell")}
    assert "jpg" in values
    assert all(v.startswith("j") for v in values)


def test_powershell_drops_any_program_name(png, monkeypatch):
    monkeypatch.chdir(png.parent)
    line = r"C:\tools\convertly.exe photo.png -t "
    assert {v for _, v in complete(line, shell="powershell")} == _png_targets()


def test_powershell_quoted_path_with_space(png, monkeypatch):
    shutil.copy(png, png.parent / "my photo.png")
    monkeypatch.chdir(png.parent)
    values = {v for _, v in complete('convertly "my photo.png" -t ', shell="powershell")}
    assert values == _png_targets()


def test_powershell_file_item_for_first_argument():
    assert ("file", "ph") in complete("convertly ph", shell="powershell")


def test_powershell_source_names_the_var():
    from convertly_cli.completion.powershell import PowerShellComplete

    src = PowerShellComplete(cli, {}, "convertly", "_CONVERTLY_COMPLETE").source()
    assert "_CONVERTLY_COMPLETE" in src
    assert "Register-ArgumentCompleter" in src
    assert "%(" not in src


def test_split_powershell_keeps_backslashes():
    from convertly_cli.completion.powershell import split_powershell

    words = split_powershell(r"convertly C:\pics\my` photo.png 'a b' -t ")
    assert words == ["convertly", r"C:\pics\my photo.png", "a b", "-t"]


def test_powershell_unclosed_quote_is_the_incomplete_word():
    assert ("file", "my ph") in complete('convertly "my ph', shell="powershell")
