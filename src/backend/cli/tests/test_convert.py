import click
import pytest

from cli.tests.conftest import run
from convertly_cli.commands.convert import parse_extra


@pytest.mark.parametrize("opt", [["--quality", "50"], ["--quality=50"]])
def test_convert(png, opt):
    r = run("convert", png, "--to", "jpg", *opt)
    assert r.exit_code == 0, r.stderr
    assert (png.parent / "photo.jpg").exists()
    assert "photo.jpg" in r.stdout


def test_unknown_option_named(png):
    r = run("convert", png, "--to", "jpg", "--bogus", "1")
    assert r.exit_code == 2
    assert "--bogus" in r.stderr


def test_unsupported(png):
    r = run("convert", png, "--to", "mp3")
    assert r.exit_code == 2
    assert r.stderr.startswith("error:")


def test_missing_file(tmp_path):
    assert run("convert", tmp_path / "nope.png", "--to", "jpg").exit_code == 3


def test_output_exists_then_overwrite(png):
    run("convert", png, "--to", "jpg")
    assert run("convert", png, "--to", "jpg").exit_code == 3
    assert run("convert", png, "--to", "jpg", "--overwrite").exit_code == 0


def test_parse_extra():
    assert parse_extra(["--a", "1", "--b=2", "--flag", "--c", "x"]) == {
        "a": "1",
        "b": "2",
        "flag": "true",
        "c": "x",
    }
    assert parse_extra(["--last"]) == {"last": "true"}
    with pytest.raises(click.UsageError):
        parse_extra(["stray"])
