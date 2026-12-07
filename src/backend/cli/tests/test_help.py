from cli.tests.conftest import run


def test_convert_help_has_examples():
    out = run("convert", "--help").stdout
    assert "Examples" in out
    assert "-t jpg" in out


def test_converter_options_in_their_own_panel(png):
    assert "Image options" in run(png, "-t", "jpg", "--help").stdout


def test_help_is_plain_when_no_color(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    assert "\x1b[" not in run("--help", color=True).output
