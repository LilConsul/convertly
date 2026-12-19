import ctypes
import html
import logging
import os
import subprocess
from types import SimpleNamespace

import pytest

from convertly_cli.common import notify
from convertly_cli.common.notify import Notice, command_for

NAME = 'it\'s "$(x)" & <b> żółć.png'
_LAUNCH = notify._launch  # the real one: every test gets a fake (`cli/tests/conftest.py`)
_RUN = notify._run
_MESSAGE_BOX = notify._message_box


def test_windows_passes_the_text_as_environment_not_in_the_script():
    argv, env = command_for(Notice("T", NAME), "win32", "Convertly")
    assert NAME not in " ".join(argv)
    assert env == {
        "CONVERTLY_TITLE": "T",
        "CONVERTLY_BODY": NAME,
        "CONVERTLY_APP_ID": "Convertly",
        "CONVERTLY_TAG": "",  # set even when empty, so an inherited one never applies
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


@pytest.fixture(autouse=True)
def _real_notifier(monkeypatch):
    """These tests check `show`, so it runs for real; each fakes what it would start or show."""
    monkeypatch.setattr(notify, "_run", _RUN)
    monkeypatch.setattr(notify, "_message_box", _MESSAGE_BOX)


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


# The start notice and the tag that lets the end notice replace it on Windows.


def test_a_windows_toast_carries_the_tag_and_the_group():
    argv, env = command_for(Notice("T", "B", tag="123-456"), "win32", "Convertly")
    assert env["CONVERTLY_TAG"] == "123-456"
    script = argv[-1]
    assert "$toast.Tag = $env:CONVERTLY_TAG" in script
    assert "$toast.Group = 'convertly'" in script
    assert "if ($env:CONVERTLY_TAG)" in script  # an untagged notice gets neither


def test_the_tag_does_not_change_what_a_notice_says():
    assert Notice("T", "B", tag="1") == Notice("T", "B")


def test_every_run_gets_its_own_tag():
    first, second = notify.new_tag(), notify.new_tag()
    assert first != second
    assert first.startswith(f"{os.getpid()}-")  # two clicks at once are two processes
    assert len(first) <= 64  # what Windows allows


class FakeProcess:
    """Stands in for a started notifier: records waits and kills, answers as told."""

    def __init__(self, *, code=0, hangs=False):
        self.code = code
        self.hangs = hangs
        self.waits = []
        self.killed = False

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if self.hangs and not self.killed:
            raise subprocess.TimeoutExpired("notifier", timeout or 0)
        return self.code

    def kill(self):
        self.killed = True


@pytest.fixture
def launched(monkeypatch):
    """The start notifiers, as (arguments, environment, process), instead of starting them."""
    calls = []

    def launch(argv, env, process=None):
        process = process or FakeProcess()
        calls.append((argv, env, process))
        return process

    monkeypatch.setattr(notify, "_launch", launch)
    return calls


def test_start_does_not_wait_for_its_notifier(monkeypatch, launched):
    monkeypatch.setattr(notify.sys, "platform", "linux")
    notify.start(Notice("Converting a.png to JPEG", "pics\n"))
    [(argv, _env, process)] = launched
    assert argv[-2:] == ["Converting a.png to JPEG", "pics "]
    assert process.waits == []


def test_the_start_notifier_has_no_window_and_no_pipes(monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: calls.append((argv, kw)))
    _LAUNCH(["notify-send", "T"], {"A": "1"})
    [(argv, options)] = calls
    assert argv == ["notify-send", "T"]
    assert options["env"] == {"A": "1"}
    # Nobody reads a pipe, which could fill up and block the notifier.
    assert options["stdin"] == options["stdout"] == options["stderr"] == subprocess.DEVNULL
    assert options["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)


@pytest.mark.usefixtures("boxes")
def test_the_end_notice_waits_for_the_start_notifier(monkeypatch, launched):
    notify.start(Notice("Converting", "pics"))
    process = launched[0][2]
    order = []

    def run(argv, **_kwargs):
        order.append(list(process.waits))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(subprocess, "run", run)
    assert notify.show(Notice("Converted", "a.png")) is True
    assert order == [[10]]  # waited, with the notifier's timeout, before the end notice ran


def test_a_start_notifier_that_hangs_is_stopped_before_the_end_notice(monkeypatch, caplog):
    hung = FakeProcess(hangs=True)
    monkeypatch.setattr(notify, "_launch", lambda _argv, _env: hung)
    notify.start(Notice("Converting", "pics"))
    fake = FakeRun()
    monkeypatch.setattr(subprocess, "run", fake)
    with caplog.at_level(logging.DEBUG, logger=notify.__name__):
        assert notify.show(Notice("Converted", "a.png")) is True
    assert hung.killed
    assert len(fake.calls) == 1
    assert all(r.levelno == logging.DEBUG for r in caplog.records)


def test_the_end_notice_waits_only_once(monkeypatch, launched):
    notify.start(Notice("Converting", "pics"))
    monkeypatch.setattr(subprocess, "run", FakeRun())
    notify.show(Notice("Converted", "a.png"))
    notify.show(Notice("Converted", "b.png"))
    assert launched[0][2].waits == [10]


def _cannot_start(_argv, _env):
    raise FileNotFoundError("no program")


@pytest.mark.parametrize(
    "launch",
    [_cannot_start, lambda _argv, _env: FakeProcess(code=1)],
    ids=["cannot start", "fails"],
)
def test_a_failed_start_notifier_is_silent(monkeypatch, caplog, boxes, launch):
    monkeypatch.setenv(notify.NO_WINDOW_VAR, "1")
    monkeypatch.setattr(notify, "_launch", launch)
    fake = FakeRun()
    monkeypatch.setattr(subprocess, "run", fake)
    with caplog.at_level(logging.DEBUG, logger=notify.__name__):
        notify.start(Notice("Converting", "pics", error=True))
        assert notify.show(Notice("Converted", "a.png")) is True
    assert boxes == []
    assert len(fake.calls) == 1
    assert all(r.levelno == logging.DEBUG for r in caplog.records)
