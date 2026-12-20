from unittest.mock import Mock

from cli.tests.conftest import run
from convertly_cli.convert import prompts
from convertly_cli.convert.suggest import available_targets


def _interactive(monkeypatch, answer="png"):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    picker = Mock(return_value=answer)
    monkeypatch.setattr(prompts, "pick_target", picker)
    return picker


def test_bad_option_value_is_reported_before_the_picker(png, monkeypatch):
    picker = _interactive(monkeypatch)
    r = run(png, "--resize", "sixseven")
    assert r.exit_code != 0
    assert "--resize" in r.stderr
    assert not picker.called


def test_unknown_option_is_reported_before_the_picker(png, monkeypatch):
    picker = _interactive(monkeypatch)
    r = run(png, "--qualty", "80")
    assert r.exit_code == 2
    assert "--quality" in r.stderr
    assert not picker.called


def test_picker_offers_only_targets_the_options_fit(png, monkeypatch):
    picker = _interactive(monkeypatch, answer="jpg")
    r = run(png, "--quality", "80")
    assert r.exit_code == 0, r.output
    assert picker.call_args.args[2] == [
        t for t in available_targets("png") if t in {"avif", "heic", "jpg"}
    ]


def test_picker_offers_every_target_without_options(png, monkeypatch):
    picker = _interactive(monkeypatch, answer="gif")
    assert run(png).exit_code == 0
    assert picker.call_args.args[2] == available_targets("png")


def test_option_error_comes_first_in_a_script_too(png):
    r = run(png, "--resize", "sixseven")
    assert "--resize" in r.stderr
    assert "needs a format" not in r.stderr


def test_picker_choices_follow_the_fitting_targets(monkeypatch):
    import questionary

    captured = {}
    monkeypatch.setattr(
        questionary,
        "select",
        lambda msg, choices, **k: captured.setdefault("c", choices) and Mock(ask=lambda: "jpg"),  # noqa: ARG005
    )
    prompts.pick_target("a.png", "png", ["jpg"])
    assert [c.value for c in captured["c"]] == ["jpg"]
