import click
import pytest
from click.testing import CliRunner

from convertly_cli.main import cli, parse_extra

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402


def run(*args):
    return CliRunner().invoke(cli, list(map(str, args)))


@pytest.fixture
def png(tmp_path):
    p = tmp_path / "photo.png"
    Image.new("RGB", (8, 8), "red").save(p)
    return p


def test_version():
    r = run("version")
    assert (r.exit_code, r.stdout.strip()) == (0, "0.1.0")


def test_formats_lists_pairs():
    r = run("formats")
    assert r.exit_code == 0
    assert "png -> jpg" in r.stdout


def test_formats_all():
    assert run("formats", "--all").exit_code == 0


def test_formats_describe():
    r = run("formats", "image")
    assert "--quality" in r.stdout
    assert "--strip-metadata" in r.stdout
    assert "Remove EXIF" in r.stdout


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


def test_every_core_error_code_has_an_exit_code():
    from convertly_cli.main import EXIT_CODES
    from convertly_core import errors

    codes = {
        cls.code
        for cls in vars(errors).values()
        if isinstance(cls, type) and issubclass(cls, errors.ConvertlyError)
    }
    assert codes <= EXIT_CODES.keys()
    assert EXIT_CODES["timeout"] == EXIT_CODES["conversion_failed"]
