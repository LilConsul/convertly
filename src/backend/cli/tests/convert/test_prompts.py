import json
import os
import sys
from typing import Literal
from unittest.mock import Mock

import pytest
import questionary

import convertly_cli.convert.command as convert_mod
from cli.tests.conftest import run, run_main
from convertly_cli.convert import prompts
from convertly_core.framework import catalog
from convertly_core.framework.catalog import Target


class _Stream:
    """A stand-in for sys.stdin / sys.stdout with a fixed isatty answer."""

    def __init__(self, *, tty: bool) -> None:
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


@pytest.fixture
def answers(monkeypatch):
    """Every questionary prompt returns the next queued answer, in the order the questions are asked."""
    queue: list[object] = []

    def prompt(*_args, **_kwargs):
        return Mock(ask=lambda: queue.pop(0))

    for name in ("confirm", "select", "text", "path"):
        monkeypatch.setattr(questionary, name, prompt)
    return queue


def _options_converter(make_converter):
    return make_converter(
        "made",
        ["png"],
        ["jpg"],
        fields={
            "quality": (int, 80),
            "strip": (bool, False),
            "mode": (Literal["fast", "slow"] | None, None),
            "tag": (str, "x"),
        },
    )


@pytest.mark.parametrize(
    ("stdin", "stdout", "expected"),
    [(True, False, False), (False, True, False), (True, True, True), (False, False, False)],
)
def test_is_interactive_needs_both_streams(monkeypatch, stdin, stdout, expected):
    monkeypatch.setattr(sys, "stdin", _Stream(tty=stdin))
    monkeypatch.setattr(sys, "stdout", _Stream(tty=stdout))
    assert prompts.is_interactive() is expected


def test_ask_options_returns_only_changed_answers(answers, make_converter):
    cls = _options_converter(make_converter)
    answers.extend([True, "90", True, "slow", ""])  # change?, quality, strip, mode, tag
    assert prompts.ask_options(cls) == {"quality": 90, "strip": True, "mode": "slow"}


def test_ask_options_omits_unchanged_answers(answers, make_converter):
    cls = _options_converter(make_converter)
    # quality typed as its default "80" (a string equal to the int default), strip kept,
    # mode left at "keep the default", tag left empty.
    answers.extend([True, "80", False, prompts._KEEP, ""])
    assert prompts.ask_options(cls) == {}


def test_ask_options_no_asks_nothing_more(answers, make_converter):
    cls = _options_converter(make_converter)
    answers.append(False)
    assert prompts.ask_options(cls) == {}
    assert answers == []


def test_flag_without_default_is_not_sent_unless_picked(answers, make_converter):
    cls = make_converter("made", ["png"], ["jpg"], fields={"flag": (bool | None, None)})
    answers.extend([True, prompts._KEEP])
    assert prompts.ask_options(cls) == {}
    answers.extend([True, True])
    assert prompts.ask_options(cls) == {"flag": True}


def test_option_argv_maps_values_to_flags(make_converter):
    cls = _options_converter(make_converter)
    argv = prompts._option_argv(cls, {"quality": 90, "strip": False, "mode": "slow"})
    assert argv == ["--quality", "90", "--no-strip", "--mode", "slow"]


def test_json_mode_never_opens_the_picker(png, monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    picker = Mock()
    monkeypatch.setattr(prompts, "pick_target", picker)
    r = run(png, "--json")
    assert r.exit_code == 2
    assert not picker.called
    assert json.loads(r.stdout)["error"]["code"] == "usage"


def test_picker_used_when_interactive(png, monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    monkeypatch.setattr(prompts, "pick_target", lambda *_args, **_kw: "gif")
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


def test_picker_offers_keep_format_first(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        questionary,
        "select",
        lambda msg, choices, **k: captured.setdefault("c", choices) and Mock(ask=lambda: "png"),  # noqa: ARG005
    )
    monkeypatch.setattr(
        catalog,
        "targets_for",
        lambda s: [Target("jpg", "image", None), Target("png", "image", None)],  # noqa: ARG005
    )
    assert prompts.pick_target("a.png", "png") == "png"
    assert [c.value for c in captured["c"]] == ["png", "jpg"]
    assert captured["c"][0].title == "png (keep format)"


def test_picker_without_same_format_target(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        questionary,
        "select",
        lambda msg, choices, **k: captured.setdefault("c", choices) and Mock(ask=lambda: "jpg"),  # noqa: ARG005
    )
    monkeypatch.setattr(catalog, "targets_for", lambda s: [Target("jpg", "image", None)])  # noqa: ARG005
    prompts.pick_target("a.webp", "webp")
    assert [c.value for c in captured["c"]] == ["jpg"]


def test_wizard_runs_and_teaches(png, monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    monkeypatch.setattr(prompts, "wizard", lambda *_: [str(png), "-t", "jpg", "--quality", "80"])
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
    monkeypatch.setattr(prompts, "pick_target", lambda *_args, **_kw: "jpg")
    spy = Mock(wraps=convert_mod.core_convert)
    monkeypatch.setattr(convert_mod, "core_convert", spy)
    r = run(png, "--quality", "80")
    assert r.exit_code == 0
    assert spy.call_args.kwargs["options"] == {"quality": 80}


def test_wizard_prefixes_convert_for_a_file_named_like_a_command(
    png, tmp_path, answers, monkeypatch
):
    named = tmp_path / "formats"  # a PNG with no extension: detected by content
    named.write_bytes(png.read_bytes())
    monkeypatch.chdir(tmp_path)  # the bare name is what the group would take as a command
    answers.extend([tmp_path / "formats", "gif", False])
    argv = prompts.wizard(commands={"formats", "version", "convert"})
    assert argv == ["convert", "formats", "-t", "gif"]
    assert run(*argv).exit_code == 0
    assert (tmp_path / "formats.gif").exists()


# --- the file browser -------------------------------------------------------------------------


def _tree(tmp_path, png_bytes):
    """A folder with hidden entries, a subfolder, an unknown file and two PNGs (b is newer)."""
    tmp_path = tmp_path / "root"
    tmp_path.mkdir()
    (tmp_path / ".git").mkdir()
    (tmp_path / "sub").mkdir()
    (tmp_path / ".env").write_text("x")
    (tmp_path / "notes.xyz").write_text("x")
    old = tmp_path / "a.png"
    old.write_bytes(png_bytes)
    new = tmp_path / "b.png"
    new.write_bytes(png_bytes)
    os.utime(old, (1_000_000_000, 1_000_000_000))
    return tmp_path, old, new


def test_browser_lists_folders_then_readable_files_newest_first(tmp_path, png):
    tmp_path, old, new = _tree(tmp_path, png.read_bytes())
    values = [c.value for c in prompts._browse_choices(tmp_path)]
    assert values == [prompts._UP, tmp_path / "sub", new, old, prompts._TYPE_PATH]


def test_browser_titles_are_coloured_and_filter_by_name(tmp_path, png):
    tmp_path, _, _ = _tree(tmp_path, png.read_bytes())
    choices = {c.value: c for c in prompts._browse_choices(tmp_path)}
    folder = choices[tmp_path / "sub"].title
    assert isinstance(folder, prompts._Title)
    assert ("class:folder", f"sub{os.sep}") in folder
    file_title = choices[tmp_path / "a.png"].title
    assert isinstance(file_title, prompts._Title)
    text = "".join(part for _, part in file_title)
    assert "png" in text.split("a.png", 1)[1]
    assert "B" in text  # the size
    assert file_title.lower() == "a.png"  # questionary's type-to-filter matches the name only


def test_pick_file_walks_into_a_folder_and_back(tmp_path, png, monkeypatch):
    tmp_path, old, _ = _tree(tmp_path, png.read_bytes())
    seen: list[list[object]] = []
    queue = [tmp_path / "sub", prompts._UP, old]

    def select(_msg, choices, **_kwargs):
        seen.append([c.value for c in choices])
        return Mock(ask=lambda: queue.pop(0))

    monkeypatch.setattr(questionary, "select", select)
    assert prompts.pick_file(tmp_path) == old
    assert seen[1] == [prompts._UP, prompts._TYPE_PATH]  # inside the empty sub folder


def test_pick_file_can_take_a_typed_path(tmp_path, png, answers):
    answers.extend([prompts._TYPE_PATH, str(png)])
    assert prompts.pick_file(tmp_path) == png


def test_pick_file_asks_again_for_an_unreadable_file(tmp_path, png, answers, capsys):
    fake = tmp_path / "fake.png"
    fake.write_text("not an image")
    answers.extend([fake, png])
    assert prompts.pick_file(tmp_path) == png
    assert "fake.png" in capsys.readouterr().err


# --- option questions -------------------------------------------------------------------------


def test_options_that_do_not_apply_to_the_target_are_not_asked(monkeypatch):
    from convertly_core.converters.image import ImageConverter

    asked: list[str] = []

    def prompt(message, *_args, **_kwargs):
        asked.append(message)
        return Mock(ask=lambda: True if message == "Change options?" else "")

    monkeypatch.setattr(questionary, "confirm", prompt)
    monkeypatch.setattr(questionary, "text", prompt)
    prompts.ask_options(ImageConverter, "png")
    assert not any(m.startswith("quality") for m in asked)
    asked.clear()
    prompts.ask_options(ImageConverter, "jpg")
    assert any(m.startswith("quality") for m in asked)


def test_typed_option_is_checked_by_the_converter():
    from convertly_core.converters.image import ImageConverter

    check = prompts._option_check(ImageConverter, "png")
    assert check("resize", "100/100") is None
    assert "WIDTHxHEIGHT" in (check("resize", "abc") or "")


def test_browser_steps_are_erased_and_the_answer_shown_once(tmp_path, png, monkeypatch, capsys):
    tmp_path, old, _ = _tree(tmp_path, png.read_bytes())
    questions: list[Mock] = []
    queue = [tmp_path / "sub", prompts._UP, old]

    def select(*_args, **_kwargs):
        question = Mock(ask=lambda: queue.pop(0))
        questions.append(question)
        return question

    monkeypatch.setattr(questionary, "select", select)
    monkeypatch.chdir(tmp_path)
    prompts.pick_file(tmp_path)
    assert all(q.application.erase_when_done is True for q in questions)
    out = capsys.readouterr().out
    assert out.count("File to convert:") == 1
    assert "a.png" in out
