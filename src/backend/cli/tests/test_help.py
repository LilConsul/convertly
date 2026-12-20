import io
import re
import sys

import pytest

from cli.tests.conftest import run

OUTPUT = [
    "--to",
    "--output-dir",
    "--name",
    "--overwrite",
    "--skip-existing",
    "--update",
    "--replace",
    "--keep-times",
]
WHEN_DONE = ["--open", "--reveal", "--notify"]
GENERAL = ["--dry-run", "--quiet", "--verbose", "--json", "--log-file", "--no-color", "--help"]


@pytest.fixture(autouse=True)
def _wide(monkeypatch):
    """Wide enough that no title, flag or hint wraps."""
    monkeypatch.setenv("COLUMNS", "300")


def panels(out: str) -> dict[str, list[str]]:
    """Each panel's title and the long flags that start its rows, in the order shown."""
    found: dict[str, list[str]] = {}
    title = ""
    for line in out.splitlines():
        if m := re.match(r"[╭┌+][─-] (.+?) [─-]+[╮┐+]", line):
            title = m[1]
            found[title] = []
        elif m := re.match(r"[│|] (--[\w-]+)", line):
            found[title].append(m[1])
    return found


def test_convert_help_has_examples():
    out = run("convert", "--help").stdout
    assert "Examples" in out
    assert "-t jpg" in out


def test_convert_flags_are_grouped():
    # A new flag outside every group would show up in an extra "Options" panel.
    shown = panels(run("convert", "--help").stdout)
    assert list(shown.items()) == [
        ("Output", OUTPUT),
        ("Several files", ["--recursive", "--jobs", "--fail-fast"]),
        ("When done", WHEN_DONE),
        ("General", GENERAL),
    ]


def test_converter_options_come_first_and_name_the_conversion(png):
    shown = panels(run(png, "-t", "jpg", "--help").stdout)
    assert list(shown) == [
        "Image options (only for PNG → JPG)",
        "Output",
        "Several files",
        "When done",
        "General",
    ]
    assert "--quality" in shown["Image options (only for PNG → JPG)"]


def test_converter_panel_starts_with_its_description(png):
    out = run(png, "-t", "jpg", "--help").stdout
    panel = out[out.index("Image options") : out.index("--quality")]
    assert "Convert between raster formats with Pillow." in panel
    # The docstring breaks this line; at this width it is whole again.
    assert "(other targets get the first frame)" in panel


def test_title_uses_the_canonical_format_name(png):
    assert "(only for PNG → JPG)" in run(png, "-t", "jpeg", "--help").stdout


def test_clip_flags_are_grouped():
    shown = panels(run("clip", "-t", "jpg", "--help").stdout)
    assert list(shown) == [
        "Image options (only for PNG → JPG)",
        "Output",
        "When done",
        "General",
    ]
    assert shown["Output"] == ["--to", "--output-dir", "--name", "--overwrite"]
    assert shown["When done"] == ["--open"]


@pytest.mark.parametrize("bare", [[], ["-t"]])
def test_without_a_target_a_hint_says_how_to_see_the_options(png, bare):
    r = run(png, "--help", *bare)
    assert r.exit_code == 0
    assert "PNG has more options, depending on the target. Add one to see them:" in r.stdout
    assert f"{png} -t jpg --help" in r.stdout
    assert r.stdout.index("more options") < r.stdout.index("Output")


def test_clip_hint_has_no_file():
    assert "clip -t jpg --help" in run("clip", "--help").stdout


def test_hint_shows_an_unusual_file_name_as_typed(png):
    odd = png.rename(png.with_name("my [red] photo.png"))
    assert f'"{odd}" -t jpg --help' in run(odd, "--help").stdout


def test_no_hint_when_there_is_nothing_to_add(png, tmp_path):
    unknown = tmp_path / "data.bin"
    unknown.write_bytes(b"\x00\x01\x02")
    for args in ([], [unknown], [tmp_path / "gone.png"], [png, png], [png, "-t", "jpg"]):
        r = run("convert", *args, "--help")
        assert r.exit_code == 0
        assert "more options" not in r.stdout


def test_help_prints_in_an_encoding_without_the_arrow_or_the_file_name(png, monkeypatch):
    from convertly_cli.app import cli

    odd = png.rename(png.with_name("фото.png"))

    def shown(*args):
        raw = io.BytesIO()
        with monkeypatch.context() as m:
            m.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252", write_through=True))
            cli.main([str(a) for a in args], prog_name="convertly", standalone_mode=False)
            return raw.getvalue().decode("cp1252")

    assert "(only for PNG to JPG)" in shown(odd, "-t", "jpg", "--help")
    assert "convertly FILE -t jpg --help" in shown(odd, "--help")


def test_help_is_plain_when_no_color(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    assert "\x1b[" not in run("--help", color=True).output
