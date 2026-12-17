"""The window behind "Other...": it is never opened here, only its `main` runs."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from convertly_cli import main as entry
from convertly_cli.integrate import console


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    folder = tmp_path / "home"
    folder.mkdir()
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(folder))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["console"])  # `main` sets it
    return folder


@pytest.fixture
def listed(tmp_path):
    """The list `convertlyw` leaves, with two files."""
    path = tmp_path / "list.json"
    path.write_text(json.dumps(["C:\\a.jpg", "C:\\写真[1].jpg"]), encoding="utf-8")
    return path


@pytest.fixture
def waits(monkeypatch):
    """How often the window waited for Enter."""
    asked = []
    monkeypatch.setattr("builtins.input", lambda prompt="": asked.append(prompt) or "")
    return asked


def test_converts_every_file_without_a_target_then_waits(listed, home, waits, monkeypatch):
    runs = []
    monkeypatch.setattr(entry, "main", lambda args: runs.append((args, Path.cwd(), len(waits))))
    console.main([str(listed)])
    [(args, folder, waited_before)] = runs
    assert args[0] == "convert"
    assert args[-2:] == ["C:\\a.jpg", "C:\\写真[1].jpg"]
    assert not {"-t", "--to", "--notify"} & set(args)
    assert folder == home
    assert waited_before == 0
    assert len(waits) == 1
    assert not listed.exists()


def test_a_list_that_cannot_be_deleted_stops_nothing(listed, waits, monkeypatch, capsys, in_use):
    in_use.add(listed.name)
    runs = []
    monkeypatch.setattr(entry, "main", runs.append)
    console.main([str(listed)])
    assert len(runs) == len(waits) == 1
    assert not capsys.readouterr().err


@pytest.mark.parametrize("error", [SystemExit(4), RuntimeError("broken")])
def test_waits_after_a_failure_too(listed, waits, monkeypatch, capsys, error):
    def fail(_args):
        raise error

    monkeypatch.setattr(entry, "main", fail)
    console.main([str(listed)])
    assert len(waits) == 1
    assert ("broken" in capsys.readouterr().err) is isinstance(error, RuntimeError)


def test_a_missing_list_is_said_and_waits(tmp_path, waits, capsys):
    console.main([str(tmp_path / "gone.json")])
    assert len(waits) == 1
    assert "gone.json" in capsys.readouterr().err


@pytest.mark.parametrize(
    "error",
    [KeyboardInterrupt(), EOFError(), RuntimeError("input(): lost sys.stdin"), ValueError()],
)
def test_ctrl_c_or_a_closed_stdin_ends_the_wait_quietly(listed, monkeypatch, capsys, error):
    def fail(_prompt=""):
        raise error

    monkeypatch.setattr(entry, "main", lambda _args: None)
    monkeypatch.setattr("builtins.input", fail)
    console.main([str(listed)])
    assert not capsys.readouterr().err


def test_ctrl_c_during_the_run_ends_quietly(listed, waits, monkeypatch, capsys):
    def fail(_args):
        raise KeyboardInterrupt

    monkeypatch.setattr(entry, "main", fail)
    console.main([str(listed)])
    assert not waits
    assert not capsys.readouterr().err


@pytest.mark.slow
def test_runs_as_a_module_and_settings_come_from_home(tmp_path, png):
    """The real thing with no terminal: no picker, so `convert` asks for a target and exits."""
    (tmp_path / "convertly.toml").write_text("max_input_size = 'nonsense'\n")
    path = tmp_path / "list.json"
    path.write_text(json.dumps([str(png)]))
    run = subprocess.run(
        [sys.executable, "-m", "convertly_cli.integrate.console", str(path)],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        cwd=tmp_path,
        env={**os.environ},
        timeout=120,
        check=True,
    )
    assert "--to needs a format" in run.stderr
    assert "Traceback" not in run.stderr
    assert "Enter" in run.stdout
