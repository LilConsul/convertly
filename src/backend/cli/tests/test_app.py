from cli.tests.conftest import run
from convertly_core import __version__


def test_version():
    r = run("version")
    assert (r.exit_code, r.stdout.strip()) == (0, __version__)


def test_short_form_converts(png):
    r = run(png, "-t", "jpg")
    assert r.exit_code == 0
    assert (png.parent / "photo.jpg").exists()


def test_explicit_convert_still_works(png):
    assert run("convert", png, "-t", "jpg").exit_code == 0


def test_option_first_reaches_convert(png):
    assert run("-t", "jpg", png).exit_code == 0


def test_subcommand_wins_over_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "formats").write_bytes(b"x")
    r = run("formats")
    assert r.exit_code == 0
    assert "png" in r.stdout


def test_no_arguments_in_a_script_prints_help_and_exits_2():
    r = run()
    assert r.exit_code == 2
    assert "Usage" in r.output


def test_version_flag():
    assert run("--version").stdout.strip().endswith(__version__)


def test_help_flags_do_not_reach_convert():
    for flag in ("--help", "-h"):
        r = run(flag)
        assert r.exit_code == 0
        assert "Usage" in r.stdout


def test_help_lists_exit_codes():
    out = run("--help").stdout
    assert "130" in out
    assert "interrupted" in out.lower()


def test_completion_does_not_run_the_wizard(monkeypatch):
    from convertly_cli import app

    def wizard_ran(_ctx):
        raise AssertionError("the wizard must not run during shell completion")

    monkeypatch.setattr(app, "no_arguments", wizard_ran)
    ctx = app.cli.make_context("convertly", [], resilient_parsing=True)
    assert ctx.params == {}
