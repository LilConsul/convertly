import ctypes
import html
import logging
import subprocess
from types import SimpleNamespace

import pytest

from convertly_cli.common import notify
from convertly_cli.common.notify import Notice, command_for

NAME = 'it\'s "$(x)" & <b> żółć.png'


def test_windows_passes_the_text_as_environment_not_in_the_script():
    argv, env = command_for(Notice("T", NAME), "win32", "Convertly")
    assert NAME not in " ".join(argv)
    assert env == {
        "CONVERTLY_TITLE": "T",
        "CONVERTLY_BODY": NAME,
        "CONVERTLY_APP_ID": "Convertly",
    }
    assert argv[0].lower().endswith("powershell.exe")
    assert "-NoProfile" in argv
    assert "-NonInteractive" in argv


def test_macos_passes_the_text_as_arguments():
    argv, env = command_for(Notice("T", NAME), "darwin", "")
    assert argv[0] == "osascript"
    assert argv[-2:] == ["T", NAME]
    assert NAME not in " ".join(argv[:-2])
    assert env == {}


def test_linux_escapes_the_markup_in_the_body():
    argv, env = command_for(Notice("T", NAME), "linux", "")
    assert argv == [
        "notify-send",
        "--app-name=Convertly",
        "--",
        "T",
        html.escape(NAME, quote=False),
    ]
    assert env == {}


class FakeRun:
    """Stands in for `subprocess.run`: records the call and answers as told."""

    def __init__(self, *, code=0, error=None):
        self.code = code
        self.error = error
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if self.error is not None:
            raise self.error
        return subprocess.CompletedProcess(argv, self.code)


@pytest.fixture
def boxes(monkeypatch):
    """Replaces the message box, so no test shows a real one."""
    shown = []
    monkeypatch.setattr(notify, "_message_box", shown.append)
    return shown


@pytest.fixture(autouse=True)
def _no_window(monkeypatch):
    monkeypatch.delenv(notify.NO_WINDOW_VAR, raising=False)


def test_show_runs_the_program_with_a_timeout(monkeypatch, boxes):
    fake = FakeRun()
    monkeypatch.setattr(subprocess, "run", fake)
    assert notify.show(Notice("T", "B")) is True
    options = fake.calls[0][1]
    assert options["timeout"] == 10
    # A program started by Explorer may have no valid stdin to hand on.
    assert options["stdin"] == subprocess.DEVNULL
    assert options["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert boxes == []


@pytest.mark.parametrize(
    "fake",
    [
        FakeRun(error=FileNotFoundError("no program")),
        FakeRun(code=1),
        FakeRun(error=subprocess.TimeoutExpired("x", 10)),
    ],
    ids=["missing", "fails", "hangs"],
)
def test_show_returns_false_and_warns(monkeypatch, caplog, boxes, fake):
    monkeypatch.setattr(subprocess, "run", fake)
    with caplog.at_level(logging.WARNING, logger=notify.__name__):
        assert notify.show(Notice("T", "B")) is False
    assert [r.levelno for r in caplog.records] == [logging.WARNING]
    assert boxes == []


def test_a_failed_error_notice_becomes_a_message_box_without_a_window(monkeypatch, boxes):
    monkeypatch.setenv(notify.NO_WINDOW_VAR, "1")
    monkeypatch.setattr(subprocess, "run", FakeRun(code=1))
    notice = Notice("T", "B", error=True)
    assert notify.show(notice) is False
    assert boxes == [notice]


def test_a_failed_success_notice_shows_no_message_box(monkeypatch, boxes):
    monkeypatch.setenv(notify.NO_WINDOW_VAR, "1")
    monkeypatch.setattr(subprocess, "run", FakeRun(code=1))
    notify.show(Notice("T", "B"))
    assert boxes == []


def test_a_shown_error_notice_shows_no_message_box(monkeypatch, boxes):
    monkeypatch.setenv(notify.NO_WINDOW_VAR, "1")
    monkeypatch.setattr(subprocess, "run", FakeRun())
    notify.show(Notice("T", "B", error=True))
    assert boxes == []


def test_a_message_box_that_raises_does_not_escape(monkeypatch):
    def broken(_notice):
        raise OSError("no desktop")

    monkeypatch.setenv(notify.NO_WINDOW_VAR, "1")
    monkeypatch.setattr(notify, "_message_box", broken)
    monkeypatch.setattr(subprocess, "run", FakeRun(code=1))
    assert notify.show(Notice("T", "B", error=True)) is False


def test_the_message_box_comes_to_the_front(monkeypatch):
    calls = []
    user32 = SimpleNamespace(MessageBoxW=lambda *args: calls.append(args))
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    monkeypatch.setattr(notify.sys, "platform", "win32")
    notify._message_box(Notice("T", "B", error=True))
    ok_icon_error, set_foreground, topmost = 0x10, 0x10000, 0x40000
    assert calls == [(None, "B", "T", ok_icon_error | set_foreground | topmost)]


def test_control_characters_are_dropped_before_sending(monkeypatch):
    monkeypatch.setattr(notify.sys, "platform", "linux")
    fake = FakeRun()
    monkeypatch.setattr(subprocess, "run", fake)
    notify.show(Notice("a\x1b[31mb", "line1\nline2\x00\x07"))
    argv, _ = fake.calls[0]
    assert argv[-2:] == ["a[31mb", "line1 line2"]


@pytest.mark.parametrize("text", ["\ud800", "a\x00b"], ids=["lone surrogate", "nul"])
@pytest.mark.usefixtures("boxes")
def test_show_survives_text_the_system_refuses(monkeypatch, text):
    def refuse(_argv, **_kwargs):
        raise ValueError("embedded null character")  # what the OS layer raises for a NUL

    monkeypatch.setattr(subprocess, "run", refuse)
    assert notify.show(Notice("T", text)) is False


@pytest.mark.usefixtures("boxes")
def test_show_survives_a_failing_command_for(monkeypatch):
    def broken(*_args):
        raise ValueError("bad")

    monkeypatch.setattr(notify, "command_for", broken)
    assert notify.show(Notice("T", "B")) is False


@pytest.mark.usefixtures("boxes")
def test_show_survives_a_failing_app_id(monkeypatch):
    def broken():
        raise OSError("registry")

    monkeypatch.setattr(notify, "_app_id", broken)
    assert notify.show(Notice("T", "B")) is False


def test_the_message_box_still_applies_after_an_unexpected_error(monkeypatch, boxes):
    def broken(*_args):
        raise UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogates not allowed")

    monkeypatch.setenv(notify.NO_WINDOW_VAR, "1")
    monkeypatch.setattr(notify, "command_for", broken)
    notice = Notice("T", "B", error=True)
    assert notify.show(notice) is False
    assert boxes == [notice]
