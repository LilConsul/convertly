import sys
from unittest.mock import Mock

import questionary

import convertly_cli.commands.convert as convert_mod
from cli.tests.conftest import run, run_main
from convertly_cli import prompts
from convertly_core.framework import catalog
from convertly_core.framework.catalog import Target


def test_picker_used_when_interactive(png, monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    monkeypatch.setattr(prompts, "pick_target", lambda name, source: "gif")  # noqa: ARG005
    r = run(png)
    assert r.exit_code == 0
    assert png.with_suffix(".gif").exists()


def test_no_prompt_when_stdout_piped(png, monkeypatch):  # Review Focus 4
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    picker = Mock()
    monkeypatch.setattr(prompts, "pick_target", picker)
    r = run(png)
    assert r.exit_code == 2
    assert not picker.called


def test_picker_disables_unavailable(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        questionary,
        "select",
        lambda msg, choices, **k: captured.setdefault("c", choices) and Mock(ask=lambda: "jpg"),  # noqa: ARG005
    )
    monkeypatch.setattr(
        catalog,
        "targets_for",
        lambda s: [Target("jpg", "image", None), Target("mp4", "video", "ffmpeg not found")],  # noqa: ARG005
    )
    assert prompts.pick_target("a.png", "png") == "jpg"
    assert captured["c"][1].disabled == "ffmpeg not found"


def test_picker_excludes_the_source_format(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        questionary,
        "select",
        lambda msg, choices, **k: captured.setdefault("c", choices) and Mock(ask=lambda: "jpg"),  # noqa: ARG005
    )
    monkeypatch.setattr(
        catalog,
        "targets_for",
        lambda s: [Target("png", "image", None), Target("jpg", "image", None)],  # noqa: ARG005
    )
    prompts.pick_target("a.png", "png")
    assert [c.value for c in captured["c"]] == ["jpg"]


def test_wizard_runs_and_teaches(png, monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    monkeypatch.setattr(prompts, "wizard", lambda: [str(png), "-t", "jpg", "--quality", "80"])
    r = run()
    assert r.exit_code == 0
    assert "Next time: convertly" in r.output
    assert "--quality 80" in r.output


def test_esc_in_picker_exits_130(png, monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    monkeypatch.setattr(prompts, "pick_target", Mock(side_effect=KeyboardInterrupt))
    assert run_main(png).exit_code == 130


def test_picker_options_given_after_it_are_parsed(png, monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    monkeypatch.setattr(prompts, "pick_target", lambda name, source: "jpg")  # noqa: ARG005
    spy = Mock(wraps=convert_mod.core_convert)
    monkeypatch.setattr(convert_mod, "core_convert", spy)
    r = run(png, "--quality", "80")
    assert r.exit_code == 0
    assert spy.call_args.kwargs["options"] == {"quality": 80}
