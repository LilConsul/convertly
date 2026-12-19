import json
from unittest.mock import Mock

import pytest

import convertly_cli.convert.command as convert_mod
from cli.tests.conftest import run, run_main
from convertly_cli.common.output import Failure, Mode, Printer, _option_label
from convertly_cli.convert import prompts
from convertly_cli.convert.suggest import can_become, unknown_option
from convertly_core.converters.image import ImageConverter
from convertly_core.errors import ErrorDetail
from convertly_core.framework import catalog, registry, requirements
from convertly_core.framework.catalog import Target
from convertly_core.framework.requirements import Module


def test_missing_file_suggests_similar(png):
    r = run(png.with_name("photo.pgn"), "-t", "jpg")
    assert r.exit_code == 3
    assert "Did you mean" in r.stderr
    assert "photo.png" in r.stderr


def test_directory_as_file(tmp_path):  # Review Focus 1; a folder needs -r (R6)
    r = run(tmp_path, "-t", "jpg")
    assert r.exit_code == 2
    assert "is a folder, not a file" in r.stderr
    assert "add -r to convert the files in it" in r.stderr
    assert "Traceback" not in r.output


def test_missing_file_shows_the_path_as_typed(png, monkeypatch):
    monkeypatch.chdir(png.parent)
    r = run("out/photo.jgp", "-t", "jpg")
    assert r.exit_code == 3
    assert "out/photo.jgp not found" in r.stderr


@pytest.mark.parametrize("tail", [["-t"], []])
def test_missing_target_in_script_lists_targets(png, tail):
    r = run(png, *tail)
    assert r.exit_code == 2
    assert (
        "--to needs a format. photo.png (png) can become: png (keep format), "
        "bmp, gif, jpg, pdf, tiff, webp" in r.stderr
    )


def test_unknown_target_did_you_mean(png):
    r = run(png, "-t", "jepg")
    assert r.exit_code == 2
    assert "Did you mean: jpg?" in r.stderr
    assert (
        "photo.png (png) can become: png (keep format), bmp, gif, jpg, pdf, tiff, webp" in r.stderr
    )


@pytest.mark.parametrize("typed", ["ap", "jpad"])
def test_unknown_target_without_a_close_match_lists_what_the_file_can_become(png, typed):
    r = run(png, "-t", typed)
    assert r.exit_code == 2
    assert f"unknown format '{typed}'" in r.stderr
    assert (
        "photo.png (png) can become: png (keep format), bmp, gif, jpg, pdf, tiff, webp" in r.stderr
    )


def test_unknown_target_in_json_lists_the_targets(png):
    error = json.loads(run(png, "-t", "jpad", "--json").stdout)["error"]
    assert error["suggestions"] == ["png", "bmp", "gif", "jpg", "pdf", "tiff", "webp"]


def test_dot_and_case_in_target(png):  # Review Focus 2
    assert run(png, "-t", "JPEG").exit_code == 0
    assert "Did you mean: png?" in run(png, "-t", ".PNG").stderr


def test_unsupported_pair_lists_possible(png):
    r = run(png, "-t", "mp3")
    assert r.exit_code == 2
    assert "can become" in r.stderr


def test_missing_tool_names_it(png, monkeypatch):
    monkeypatch.setattr(
        ImageConverter, "requires", (Module("no_such_mod", extra="image", package="Pillow"),)
    )
    requirements.clear_cache()
    r = run(png, "-t", "jpg")
    assert r.exit_code == 5
    assert "Pillow not installed" in r.stderr
    assert "make install-cli" in r.stderr


def test_unknown_option_did_you_mean(png):
    r = run_main(png, "-t", "jpg", "--qualty", "80")
    assert r.exit_code == 2
    assert "--quality" in r.stderr
    assert "Options for image:" in r.stderr
    assert "--quality" in r.stderr.split("Options for image:")[1]


def test_invalid_value_names_option(png):
    r = run(png, "-t", "png", "--quality", "80")
    assert r.exit_code == 2
    assert "quality only applies to jpg output" in r.stderr


def test_json_error_for_usage(png):
    r = run(png, "--json")
    body = json.loads(r.stdout)["error"]
    assert body["code"] == "usage"
    assert "jpg" in body["suggestions"]


def test_json_error_for_click_usage_error(png):
    r = run_main(png, "-t", "jpg", "--qualty", "80", "--json")
    body = json.loads(r.stdout)["error"]
    assert r.exit_code == 2
    assert body["code"] == "usage"
    assert "--quality" in body["message"]
    assert "--quality" in body["suggestions"]


def test_unexpected_exception_is_one_line(png, monkeypatch):  # Review Focus 5
    monkeypatch.setattr(convert_mod, "core_convert", Mock(side_effect=RuntimeError("boom")))
    r = run_main(png, "-t", "jpg")
    assert r.exit_code == 1
    assert "Traceback" not in r.stderr
    lines = [line for line in r.stderr.splitlines() if line.strip()]
    assert lines == ["Error: unexpected error: boom"]


def test_ctrl_c_exits_130(png, monkeypatch):
    monkeypatch.setattr(convert_mod, "core_convert", Mock(side_effect=KeyboardInterrupt))
    r = run_main(png, "-t", "jpg")
    assert r.exit_code == 130
    assert "Interrupted." in r.stderr


def test_typo_option_before_file_reports_the_option(png):  # deferred review note
    r = run_main("--qualty", "80", png, "-t", "jpg")
    assert r.exit_code == 2
    assert "--qualty" in r.stderr
    assert "--quality" in r.stderr
    assert "not found" not in r.stderr


def test_can_become_offers_keep_format_first():
    assert (
        can_become("photo.png", "png")
        == "photo.png (png) can become: png (keep format), bmp, gif, jpg, pdf, tiff, webp"
    )


def test_unknown_option_hint_lists_the_converter_options():
    cls = registry.find("png", "jpg")
    failure = unknown_option(cls, "--qualty")
    assert failure.code == "usage"
    assert failure.suggestions == ["--quality"]
    assert failure.hint is not None
    assert failure.hint.startswith("Options for image:")
    assert "--quality" in failure.hint
    assert "--strip-metadata/--no-strip-metadata" in failure.hint


@pytest.mark.parametrize(
    ("loc", "label"),
    [
        ((), ""),
        (("sizes", 0), "--sizes"),
        (("quality",), "--quality"),
        (("min_ssim",), "--min-ssim"),
    ],
)
def test_option_label_uses_first_location_part(loc, label):
    assert _option_label(loc) == label


def test_field_error_without_location_is_the_bare_message(capsys):
    detail = ErrorDetail(loc=(), msg="sizes must be ordered", type="value_error")
    with pytest.raises(SystemExit):
        Printer(Mode.PLAIN).fail(Failure("invalid_options", "bad", [detail], [], None))
    err = capsys.readouterr().err
    assert "sizes must be ordered" in err
    assert "--:" not in err


def test_quiet_mode_still_reports_errors_on_stderr(png):  # spec 5.6: quiet silences results only
    r = run(png, "-t", "mp3", "-q")
    assert r.exit_code == 2
    assert "Error:" in r.stderr


def test_unknown_option_after_a_missing_file_reports_the_file(png):
    r = run(png.with_name("missing.png"), "-t", "jpg", "--bogus", "1")
    assert r.exit_code == 3
    assert "missing.png not found" in r.stderr


def test_unexpected_exception_reaches_the_log_file(png, monkeypatch, tmp_path):
    monkeypatch.setattr(convert_mod, "core_convert", Mock(side_effect=RuntimeError("boom")))
    log = tmp_path / "c.log"
    r = run_main(png, "-t", "jpg", "--log-file", log)
    assert r.exit_code == 1
    text = log.read_text(encoding="utf-8")
    assert "Traceback" in text
    assert "boom" in text


def test_unexpected_exception_prints_traceback_with_verbose(png, monkeypatch):
    monkeypatch.setattr(convert_mod, "core_convert", Mock(side_effect=RuntimeError("boom")))
    r = run_main(png, "-t", "jpg", "-v")
    assert r.exit_code == 1
    assert "Traceback" in r.stderr


@pytest.fixture
def pdf(tmp_path, isolated_registry):  # noqa: ARG001 - start with an empty registry
    """A known format with no converter in the test registry."""
    p = tmp_path / "report.pdf"
    p.write_bytes(b"%PDF-1.4\n%test\n")
    return p


def test_no_targets_in_a_terminal_does_not_open_the_picker(pdf, monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    picker = Mock(side_effect=AssertionError("the picker opened"))
    monkeypatch.setattr(prompts, "pick_target", picker)
    r = run_main(pdf)
    assert r.exit_code == 2
    assert "report.pdf (pdf) can become: no format on this machine" in r.stderr
    assert "unexpected error" not in r.stderr


def test_all_targets_disabled_fails_like_no_targets(png, monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    picker = Mock(side_effect=AssertionError("the picker opened"))
    monkeypatch.setattr(prompts, "pick_target", picker)
    monkeypatch.setattr(
        catalog,
        "targets_for",
        lambda s: [Target("jpg", "image", "Pillow not installed")],  # noqa: ARG005
    )
    r = run_main(png)
    assert r.exit_code == 2
    assert "photo.png (png) can become: no format on this machine" in r.stderr
    assert not picker.called


def test_wizard_rejects_a_file_with_no_targets(pdf):
    assert prompts._valid_file(str(pdf)) == (
        "--to needs a format. report.pdf (pdf) can become: no format on this machine"
    )


def test_unknown_option_alone_is_a_usage_error():
    r = run_main("--verison")
    assert r.exit_code == 2
    assert "Did you mean" in r.stderr
    assert "--version" in r.stderr
    assert "not found" not in r.stderr


def test_unknown_option_alone_json_code_is_usage():
    r = run_main("--verison", "--json")
    body = json.loads(r.stdout)["error"]
    assert r.exit_code == 2
    assert body["code"] == "usage"
    assert "--version" in body["suggestions"]


def test_log_file_in_a_missing_folder_is_an_input_error(png, tmp_path):
    r = run_main(png, "-t", "jpg", "--log-file", tmp_path / "missing" / "c.log")
    assert r.exit_code == 3
    assert "cannot open log file" in r.stderr
    assert "unexpected error" not in r.stderr
