import json
import re
from unittest.mock import Mock

import pytest

import convertly_cli.convert.command as convert_mod
from cli.tests.conftest import run, run_main
from convertly_cli.convert.command import Scan, prescan
from convertly_core.framework.models import ConversionResult

Image = pytest.importorskip("PIL.Image")  # the module needs Pillow; skip it when missing

# The last letter of this name is Cyrillic on purpose: non-ASCII names must survive.
UNICODE_NAME = f"my ph{chr(0xF6)}t{chr(0x43E)}"


@pytest.mark.parametrize(
    "args",
    [
        ["photo.png", "-t", "jpg", "--quality", "80"],
        ["--quality", "80", "photo.png", "-t", "jpg"],
        ["-tjpg", "photo.png", "--quality=80"],
        ["--to=jpg", "--quality", "80", "photo.png"],
    ],
)
def test_generated_option_anywhere(png, monkeypatch, args):
    spy = Mock(wraps=convert_mod.core_convert)
    monkeypatch.setattr(convert_mod, "core_convert", spy)
    monkeypatch.chdir(png.parent)
    r = run(*args)
    assert r.exit_code == 0, r.output
    assert spy.call_args.kwargs["options"] == {"quality": 80}


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["photo.png", "-t", "png"], Scan(files=("photo.png",), target="png", target_given=False)),
        (["photo.png", "-tpng"], Scan(files=("photo.png",), target="png", target_given=False)),
        (
            ["--to", "png", "photo.png"],
            Scan(files=("photo.png",), target="png", target_given=False),
        ),
        (["--to=png", "photo.png"], Scan(files=("photo.png",), target="png", target_given=False)),
        (["photo.png", "-t"], Scan(files=("photo.png",), target=None, target_given=True)),
        (
            ["-t", "--quality", "80", "photo.png"],
            Scan(files=("photo.png",), target=None, target_given=True),
        ),
        (["-o", "out", "photo.png"], Scan(files=("photo.png",), target=None, target_given=False)),
        (
            ["--quality", "80", "photo.png"],
            Scan(files=("photo.png",), target=None, target_given=False),
        ),
        (["--", "photo.png"], Scan(files=("photo.png",), target=None, target_given=False)),
        # short clusters: a value option ends the cluster and takes the rest or the next arg
        (["-vo", "out", "photo.png"], Scan(files=("photo.png",), target=None, target_given=False)),
        (["-vtjpg", "photo.png"], Scan(files=("photo.png",), target="jpg", target_given=False)),
        (["-qv", "photo.png", "-t"], Scan(files=("photo.png",), target=None, target_given=True)),
    ],
)
def test_prescan(args, expected):
    assert prescan(args) == expected


def test_prescan_collects_every_file():
    assert prescan(["a.png", "-t", "webp", "b.jpg"]).files == ("a.png", "b.jpg")


@pytest.mark.parametrize(
    "args",
    [
        ["a.png", "-j", "2", "--name", "{stem}-x.{ext}", "b.jpg"],
        ["a.png", "--overwrite", "-r", "--skip-existing", "b.jpg"],
        ["a.png", "--quality", "80", "b.jpg"],
    ],
)
def test_prescan_skips_option_values(args):
    assert prescan(args).files == ("a.png", "b.jpg")


@pytest.mark.parametrize(
    ("args", "unknown"),
    [
        (["a.png", "--qualty", "80"], True),
        (["-Q", "80", "a.png"], True),
        (["-vx", "a.png"], True),
        (["-ox", "a.png", "--quality=80", "--no-strip-metadata", "-rv"], False),
    ],
)
def test_prescan_notes_an_unknown_option(args, unknown):
    assert prescan(args).unknown_option is unknown


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (
            ["--overwritee", "{png}", "-t", "jpg"],
            "No such option '--overwritee'. Did you mean '--overwrite'?",
        ),
        (["{png}", "-t", "jpg", "-Q", "80"], "No such option '-Q'."),
        (
            ["--qualty", "80", "{png}", "-t", "jpg"],
            "No such option '--qualty'. Did you mean '--quality'?",
        ),
    ],
)
def test_unknown_option_with_one_file_keeps_its_error(png, args, expected):
    """A typo whose value (or the file after it) looks like a second FILE is still one file."""
    r = run_main(*(str(png) if a == "{png}" else a for a in args))
    assert r.exit_code == 2
    assert expected in r.stderr
    assert "several files" not in r.stderr


def _parsed(*args):
    return convert_mod.convert.make_context("convert", [str(a) for a in args])


def test_several_files_parse_leniently(png):
    other = png.with_name("other.png")
    ctx = _parsed(png, "-t", "jpg", "--quality", "80", other, "--json")
    assert ctx.params["files"] == (png, other)
    assert ctx.args == ["--quality", "80"]
    assert convert_mod.converter_of(ctx) is None
    assert ctx.params["json"] is True


def test_recursive_single_file_parses_leniently(png):
    ctx = _parsed("-vr", png, "-t", "jpg", "--quality", "80")
    assert ctx.params["files"] == (png,)
    assert ctx.args == ["--quality", "80"]
    assert convert_mod.converter_of(ctx) is None


def test_single_file_keeps_its_converter(png):
    ctx = _parsed(png, "-t", "jpg", "--quality", "80")
    assert ctx.params["files"] == (png,)
    assert ctx.args == []
    assert convert_mod.converter_of(ctx) is not None


def test_batch_flags_parse(png):
    ctx = _parsed(png, "-t", "jpg", "-j", "3", "--name", "{stem}.{ext}", "--update", "--fail-fast")
    assert (ctx.params["jobs"], ctx.params["name_template"]) == (3, "{stem}.{ext}")
    assert ctx.params["update"]
    assert ctx.params["fail_fast"]
    assert not ctx.params["skip_existing"]


def test_jobs_must_be_positive(png):
    r = run(png, "-t", "jpg", "-j", "0")
    assert r.exit_code == 2


@pytest.mark.parametrize(
    "flags",
    [
        ["--update", "--overwrite"],
        ["--skip-existing", "--update"],
        ["--overwrite", "--skip-existing"],
    ],
)
def test_flags_exclusive(png, flags):
    r = run(png, "-t", "jpg", *flags)
    assert r.exit_code == 2
    assert "--overwrite, --skip-existing and --update cannot be combined" in r.stderr


def test_only_user_set_options_reach_core(png, monkeypatch):
    spy = Mock(wraps=convert_mod.core_convert)
    monkeypatch.setattr(convert_mod, "core_convert", spy)
    run(png, "-t", "jpg", "--no-strip-metadata")
    assert spy.call_args.kwargs["options"] == {"strip_metadata": False}
    assert spy.call_args.kwargs["options_are_strings"] is False


def test_context_help_shows_converter_options(png):
    out = run(png, "-t", "jpg", "--help").stdout
    assert "--quality" in out
    assert "1<=x<=100" in out.replace(" ", "")


def test_plain_result_line_when_piped(png):
    out = run(png, "-t", "jpg").stdout
    assert re.match(r"photo\.png -> photo\.jpg  \S+ \S+ -> \S+ \S+ \([+-]\d+%\)  \d+\.\d s", out)


def test_json_result_matches_conversion_result(png):
    r = run(png, "-t", "jpg", "--json")
    assert ConversionResult.model_validate_json(r.stdout).target_format == "jpg"


def test_quiet_prints_nothing(png):
    r = run(png, "-t", "jpg", "-q")
    assert r.exit_code == 0
    assert r.stdout == ""


def test_spaces_and_unicode_in_name(tmp_path):  # Review Focus 3
    src = tmp_path / f"{UNICODE_NAME}.png"
    Image.new("RGB", (4, 4)).save(src)
    r = run(src, "-t", "jpg")
    assert r.exit_code == 0
    assert f"{UNICODE_NAME}.jpg" in r.stdout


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
    assert r.stderr.startswith("Error:")


def test_bare_target_is_usage_error(png):
    r = run(png, "-t")
    assert r.exit_code == 2
    assert "--to" in r.stderr


def test_missing_target_is_usage_error(png):
    r = run(png)
    assert r.exit_code == 2


def test_missing_file(tmp_path):
    assert run("convert", tmp_path / "nope.png", "--to", "jpg").exit_code == 3


def test_unknown_option_before_missing_file_reports_the_file(tmp_path):
    r = run("--quality", "80", tmp_path / "missing.png", "-t", "jpg")
    assert r.exit_code == 3
    assert "missing.png not found" in r.stderr


def test_unknown_format_after_unknown_option_is_unsupported(png):
    r = run("--quality", "80", png, "-t", "jepg")
    assert r.exit_code == 2
    assert r.stderr.startswith("Error:")


def test_unknown_pair_with_unknown_option_is_reported_as_pair(png):
    r = run(png, "-t", "mp3", "--quality", "1")
    assert r.exit_code == 2
    assert r.stderr.startswith("Error:")


def test_option_in_short_cluster_is_not_dropped(png, monkeypatch):
    spy = Mock(wraps=convert_mod.core_convert)
    monkeypatch.setattr(convert_mod, "core_convert", spy)
    out = png.parent / "out"
    out.mkdir()
    r = run("-vo", out, png, "-t", "jpg", "--quality", "1")
    assert r.exit_code == 0, r.stderr
    assert spy.call_args.kwargs["options"] == {"quality": 1}


def test_typo_option_in_short_cluster_is_reported(png):
    out = png.parent / "out"
    out.mkdir()
    r = run("-vo", out, png, "-t", "jpg", "--qualty", "1")
    assert r.exit_code == 2
    assert "--qualty" in r.stderr


def test_output_exists_then_overwrite(png):
    run("convert", png, "--to", "jpg")
    assert run("convert", png, "--to", "jpg").exit_code == 3
    assert run("convert", png, "--to", "jpg", "--overwrite").exit_code == 0


def test_keep_format_writes_a_numbered_copy(png):
    r = run(png, "-t", "png", "--resize", "4x4")
    assert r.exit_code == 0
    assert png.with_name("photo-1.png").exists()


def test_output_exists_says_how_to_replace_it(png):
    run(png, "-t", "jpg")
    r = run_main(png, "-t", "jpg")
    assert r.exit_code == 3
    assert "--overwrite" in r.stderr
    assert "pass overwrite" not in r.stderr


@pytest.fixture
def jpg(tmp_path):
    p = tmp_path / "photo.jpg"
    Image.effect_noise((128, 128), 40).convert("RGB").save(p, quality=95)
    return p


def test_convert_jpg_to_webp_prints_savings(jpg):
    r = run(jpg, "-t", "webp")
    assert r.exit_code == 0
    assert "SSIM" in r.stdout


def test_convert_webp_json_has_report(jpg):
    r = run(jpg, "-t", "webp", "--json")
    assert r.exit_code == 0
    report = json.loads(r.stdout)["report"]
    assert report["kind"] == "webp"
    assert "saved_percent" in report


def test_target_size_unreachable_exit_2(jpg):
    r = run(jpg, "-t", "webp", "--target-size", "10")
    assert r.exit_code == 2
    assert "smallest" in r.output
    assert re.search(r"\d+(\.\d)? (B|kB)", r.output)


def test_target_size_unreachable_says_it_once(jpg):
    r = run(jpg, "-t", "webp", "--target-size", "10", "--no-color")

    assert r.stderr.count("Cannot reach") == 1


def test_target_size_unreachable_json_keeps_the_field_error(jpg):
    r = run(jpg, "-t", "webp", "--target-size", "10", "--json")

    assert json.loads(r.stdout)["error"]["errors"][0]["loc"] == ["target_size"]
