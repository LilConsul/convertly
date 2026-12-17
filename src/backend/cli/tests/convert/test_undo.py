"""Ctrl+Z in Explorer for a right-click conversion: the new files are put back by one shell copy.

Every test uses a fake copier, except one that runs the real shell copy on Windows, into a
temporary folder and without the allow-undo flag, so the user's undo history stays as it was.
"""

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from cli.tests.conftest import run
from convertly_cli.common import notify
from convertly_cli.common.notify import Notice
from convertly_cli.convert import notices, undo
from convertly_cli.convert.undo import system_copier as real_system_copier
from convertly_cli.integrate import gather

if TYPE_CHECKING:
    from collections.abc import Callable

Image = pytest.importorskip("PIL.Image")


_LEFT_BEHIND: dict[str, Callable[[bytes], bytes]] = {
    # Ours, stopped at its time limit halfway through.
    "partial": lambda data: data[: len(data) // 2],
    # Ours, stopped halfway into a file it had made full size first.
    "preallocated": lambda data: data[: len(data) // 2] + bytes(len(data) - len(data) // 2),
    # Someone else's.
    "same size": lambda data: data[:2] + b"y" * (len(data) - 2),
    "smaller": lambda _data: b"x",
    "taken": lambda _data: b"someone else's",
}


class FakeCopier:
    """Stands in for the shell copy: copies the staged files into the folder, or fails as told."""

    def __init__(self, *, fail: str | None = None, events: list[object] | None = None) -> None:
        self.fail = fail
        self.calls: list[tuple[Path, Path, list[str]]] = []
        self.folder_during: dict[Path, list[str]] = {}
        self.events = events if events is not None else []

    def __call__(self, staging: Path, folder: Path) -> bool:
        staged = sorted(p.name for p in staging.iterdir())
        self.calls.append((staging, folder, staged))
        self.folder_during[folder] = sorted(p.name for p in folder.iterdir())
        self.events.append("copy")
        match self.fail:
            case "start":
                raise OSError("powershell.exe was not found")
            case "timeout":
                return False
            case "one missing":
                shutil.copy2(staging / staged[0], folder / staged[0])
                return False
            case str(left) if left in _LEFT_BEHIND:  # the copy stopped, or someone took the name
                for name in staged:
                    (folder / name).write_bytes(_LEFT_BEHIND[left]((staging / name).read_bytes()))
                return False
        for name in staged:
            shutil.copy2(staging / name, folder / name)
        return True


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _staging_left(*folders: Path) -> list[Path]:
    return [p for folder in folders for p in folder.iterdir() if p.name.startswith(".convertly")]


def _snapshot(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}


# place: the files of the run go into a staging folder and come back by one copy per folder.


def test_the_outputs_end_at_their_names_with_the_same_bytes(tmp_path):
    outputs = [_write(tmp_path / f"{n}.png", f"image {n}".encode()) for n in range(3)]
    where = undo.place(outputs, FakeCopier())
    assert where == {path: path for path in outputs}
    assert [p.read_bytes() for p in outputs] == [b"image 0", b"image 1", b"image 2"]
    assert not _staging_left(tmp_path)


def test_nothing_else_in_the_folder_moves(tmp_path):
    others = {
        "photo.jpg": b"the input",
        "old.png": b"an output from before",
        "notes.txt": b"something else",
    }
    for name, data in others.items():
        _write(tmp_path / name, data)
    _write(tmp_path / "sub" / "deep.png", b"in a subfolder")
    times = {name: (tmp_path / name).stat().st_mtime_ns for name in others}
    new = _write(tmp_path / "photo.png", b"new")
    copier = FakeCopier()
    undo.place([new], copier)
    [(_staging, _folder, staged)] = copier.calls
    assert staged == ["photo.png"]
    assert "photo.png" not in copier.folder_during[tmp_path]
    assert {"photo.jpg", "old.png", "notes.txt", "sub"} <= set(copier.folder_during[tmp_path])
    assert _snapshot(tmp_path) == {**others, "photo.png": b"new"}
    assert {name: (tmp_path / name).stat().st_mtime_ns for name in others} == times
    assert (tmp_path / "sub" / "deep.png").read_bytes() == b"in a subfolder"


def test_one_copy_per_output_folder(tmp_path):
    first = [_write(tmp_path / "a" / f"{n}.png", b"a") for n in range(2)]
    second = [_write(tmp_path / "b" / "0.png", b"b")]
    copier = FakeCopier()
    undo.place([*first, *second], copier)
    assert [(folder.name, staged) for _s, folder, staged in copier.calls] == [
        ("a", ["0.png", "1.png"]),
        ("b", ["0.png"]),
    ]
    for staging, folder, _staged in copier.calls:
        assert staging.parent.parent == folder  # the same volume: the files move by rename
        assert re.fullmatch(r"\.convertly-undo-[0-9a-f]{8}", staging.parent.name)
    assert not _staging_left(tmp_path / "a", tmp_path / "b")


@pytest.mark.skipif(sys.platform != "win32", reason="the hidden attribute is Windows'")
def test_the_staging_folder_is_hidden(tmp_path):
    hidden = []

    def copier(staging, folder):
        hidden.append(bool(staging.parent.stat().st_file_attributes & 2))  # FILE_ATTRIBUTE_HIDDEN
        return FakeCopier()(staging, folder)

    undo.place([_write(tmp_path / "a.png", b"a")], copier)
    assert hidden == [True]


@pytest.mark.parametrize("fail", ["start", "timeout", "one missing"])
def test_a_copy_that_fails_moves_every_file_back(tmp_path, fail):
    outputs = [_write(tmp_path / f"{n}.png", f"image {n}".encode()) for n in range(3)]
    _write(tmp_path / "photo.jpg", b"the input")
    where = undo.place(outputs, FakeCopier(fail=fail))
    assert where == {path: path for path in outputs}
    assert _snapshot(tmp_path) == {
        "0.png": b"image 0",
        "1.png": b"image 1",
        "2.png": b"image 2",
        "photo.jpg": b"the input",
    }
    assert not _staging_left(tmp_path)


def test_a_destination_taken_meanwhile_keeps_both_files(tmp_path):
    new = _write(tmp_path / "photo.png", b"ours")
    _write(tmp_path / "photo (1).png", b"another one from before")
    where = undo.place([new], FakeCopier(fail="taken"))
    assert where == {new: tmp_path / "photo (2).png"}
    assert _snapshot(tmp_path) == {
        "photo.png": b"someone else's",
        "photo (1).png": b"another one from before",
        "photo (2).png": b"ours",
    }
    assert not _staging_left(tmp_path)


def test_our_own_partial_copy_is_replaced_by_the_whole_file(tmp_path):
    new = _write(tmp_path / "photo.png", os.urandom(1000))
    data = new.read_bytes()
    where = undo.place([new], FakeCopier(fail="partial"))
    assert where == {new: new}
    assert _snapshot(tmp_path) == {"photo.png": data}
    assert not _staging_left(tmp_path)


def test_our_own_copy_stopped_after_making_it_full_size_is_replaced(tmp_path):
    new = _write(tmp_path / "photo.png", b"\x01" * 1000)
    where = undo.place([new], FakeCopier(fail="preallocated"))
    assert where == {new: new}
    assert _snapshot(tmp_path) == {"photo.png": b"\x01" * 1000}
    assert not _staging_left(tmp_path)


def test_a_file_of_the_same_size_that_is_not_ours_stays(tmp_path):
    new = _write(tmp_path / "photo.png", b"ours, and longer")
    where = undo.place([new], FakeCopier(fail="same size"))
    assert where == {new: tmp_path / "photo (1).png"}
    assert _snapshot(tmp_path) == {
        "photo.png": b"ouyyyyyyyyyyyyyy",
        "photo (1).png": b"ours, and longer",
    }


def test_a_smaller_file_that_is_not_ours_stays(tmp_path):
    new = _write(tmp_path / "photo.png", b"ours, and longer")
    where = undo.place([new], FakeCopier(fail="smaller"))
    assert where == {new: tmp_path / "photo (1).png"}
    assert _snapshot(tmp_path) == {"photo.png": b"x", "photo (1).png": b"ours, and longer"}


def _stranded(folder: Path, name: str = ".convertly-undo-0badf00d") -> Path:
    root = folder / name
    _write(root / "owner", b"")
    _write(root / "files" / "lost.png", b"stranded output")
    return root


def test_a_stranded_staging_folder_whose_run_is_gone_is_recovered(tmp_path):
    root = _stranded(tmp_path)
    new = _write(tmp_path / "photo.png", b"new")
    undo.place([new], FakeCopier())
    assert _snapshot(tmp_path) == {"lost.png": b"stranded output", "photo.png": b"new"}
    assert not root.exists()


def test_a_stranded_file_whose_name_is_taken_is_kept_beside(tmp_path):
    _stranded(tmp_path)
    _write(tmp_path / "lost.png", b"someone else's")
    undo.place([_write(tmp_path / "photo.png", b"new")], FakeCopier())
    assert _snapshot(tmp_path) == {
        "lost.png": b"someone else's",
        "lost (1).png": b"stranded output",
        "photo.png": b"new",
    }
    assert not _staging_left(tmp_path)


def test_a_staging_folder_of_a_run_still_going_is_left_alone(tmp_path):
    root = _stranded(tmp_path)
    fd = gather.try_hold(root / "owner")
    assert fd is not None
    try:
        new = _write(tmp_path / "photo.png", b"new")
        copier = FakeCopier()
        undo.place([new], copier)
    finally:
        gather.let_go(fd)
    assert (root / "files" / "lost.png").read_bytes() == b"stranded output"
    assert new.read_bytes() == b"new"
    assert [staging.parent for staging, _f, _s in copier.calls] != [root]
    assert _staging_left(tmp_path) == [root]


def test_a_staging_name_that_clashes_is_drawn_again(tmp_path, monkeypatch):
    taken = _stranded(tmp_path, ".convertly-undo-aaaaaaaa")
    fd = gather.try_hold(taken / "owner")  # alive, so it stays
    assert fd is not None
    names = iter(["aaaaaaaa", "bbbbbbbb"])
    monkeypatch.setattr(undo.secrets, "token_hex", lambda _n: next(names))
    copier = FakeCopier()
    try:
        undo.place([_write(tmp_path / "photo.png", b"new")], copier)
    finally:
        gather.let_go(fd)
    assert [staging.parent.name for staging, _f, _s in copier.calls] == [".convertly-undo-bbbbbbbb"]


def test_a_file_that_is_gone_is_left_out(tmp_path):
    kept = _write(tmp_path / "a.png", b"a")
    gone = tmp_path / "gone.png"
    copier = FakeCopier()
    where = undo.place([kept, gone], copier)
    assert where == {kept: kept, gone: gone}
    assert [staged for _s, _f, staged in copier.calls] == [["a.png"]]
    assert not _staging_left(tmp_path)


def test_a_folder_that_takes_no_staging_folder_is_left_as_it_is(tmp_path, monkeypatch):
    new = _write(tmp_path / "a.png", b"a")

    def refuse(*_args, **_kwargs):
        raise PermissionError("read-only")

    monkeypatch.setattr(Path, "mkdir", refuse)
    copier = FakeCopier()
    assert undo.place([new], copier) == {new: new}
    assert not copier.calls
    assert new.read_bytes() == b"a"


def test_off_windows_nothing_is_placed(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert real_system_copier() is None


def test_on_windows_the_copy_allows_undo(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    copier = real_system_copier()
    assert isinstance(copier, undo.ShellCopy)
    assert copier.flags == 4 | 64 | 1024  # never yes-to-all: the shell must not replace a file


# The shell copy itself: PowerShell gets the paths as data, never in its script.


def test_the_script_refuses_a_taken_name_before_copying_and_shares_while_waiting():
    argv, _env = undo.ShellCopy(1024).command(Path("s"), Path("f"), wait=30)
    script = argv[-1]
    assert script.index("exit 3") < script.index("CopyHere")
    assert "'ReadWrite'" in script
    shared = script[script.index("'ReadWrite'") : script.index("catch [IO.IOException]")]
    assert "LastWriteTimeUtc" in shared  # a full length alone may be a copy still going
    assert "'None'" not in script


def test_a_network_folder_gets_more_time(tmp_path):
    staging = _write(tmp_path / "staging" / "a.png", b"a" * 50_000_000).parent
    assert undo.copy_seconds(staging, Path(r"\\server\share\pics")) > undo.copy_seconds(
        staging, tmp_path
    )


def test_the_shell_copy_passes_paths_as_data(tmp_path):
    staging = tmp_path / "$(evil) 'quoted' & ü"
    folder = tmp_path
    argv, env = undo.ShellCopy(1024).command(staging, folder, wait=30)
    script = argv[-1]
    assert str(staging) not in script
    assert str(folder) not in script
    assert env["CONVERTLY_STAGING"] == str(staging)
    assert env["CONVERTLY_FOLDER"] == str(folder)
    assert env["CONVERTLY_FLAGS"] == "1024"
    assert env["CONVERTLY_WAIT"] == "30"
    assert Path(argv[0]).name == "powershell.exe"


def _staged(tmp_path):
    staging = tmp_path / "staging"
    _write(staging / "a.png", b"a")
    return staging


@pytest.mark.parametrize(
    "error", [OSError("not found"), subprocess.TimeoutExpired("powershell", 1), ValueError("NUL")]
)
def test_a_shell_copy_that_cannot_run_says_so(tmp_path, monkeypatch, error):
    def fail(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(subprocess, "run", fail)
    assert undo.ShellCopy(1024)(_staged(tmp_path), tmp_path) is False


@pytest.mark.parametrize(("code", "done"), [(0, True), (1, False)])
def test_the_shell_copy_runs_hidden_and_bounded(tmp_path, monkeypatch, code, done):
    seen = {}

    def fake_run(argv, **kwargs):
        seen.update(kwargs, argv=argv)
        return subprocess.CompletedProcess(argv, code)

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert undo.ShellCopy(1024)(_staged(tmp_path), tmp_path) is done
    assert seen["stdin"] == seen["stdout"] == seen["stderr"] == subprocess.DEVNULL
    assert seen["timeout"] > int(seen["env"]["CONVERTLY_WAIT"])
    if sys.platform == "win32":
        assert seen["creationflags"] == subprocess.CREATE_NO_WINDOW


@pytest.mark.slow
@pytest.mark.skipif(sys.platform != "win32", reason="the Windows shell")
def test_the_real_shell_copy_puts_the_files_back(tmp_path):
    # Without ALLOW_UNDO (64): a test run adds nothing to the user's undo history in Explorer.
    flags = undo.NO_UI | undo.NO_ERROR_UI
    assert not flags & 64
    outputs = [_write(tmp_path / f"{n} ü.png", os.urandom(100_000)) for n in range(2)]
    data = [p.read_bytes() for p in outputs]
    _write(tmp_path / "photo.jpg", b"the input")
    shell, finished = undo.ShellCopy(flags), []

    def copier(staging, folder):
        finished.append(shell(staging, folder))
        return finished[-1]

    where = undo.place(outputs, copier)
    assert finished == [True]  # the shell copied them: they were not only moved back
    assert where == {path: path for path in outputs}
    assert [p.read_bytes() for p in outputs] == data
    assert (tmp_path / "photo.jpg").read_bytes() == b"the input"
    assert not _staging_left(tmp_path)


@pytest.mark.slow
@pytest.mark.skipif(sys.platform != "win32", reason="the Windows shell")
def test_the_real_shell_copy_never_replaces_a_taken_name(tmp_path):
    new = _write(tmp_path / "photo.png", b"ours")
    shell, finished = undo.ShellCopy(undo.NO_UI | undo.NO_ERROR_UI), []

    def copier(staging, folder):
        (folder / "photo.png").write_bytes(b"someone else's")  # taken just before the copy
        started = time.monotonic()
        finished.append(shell(staging, folder))
        finished.append(time.monotonic() - started < 10)  # no waiting out the deadline
        return finished[0]

    where = undo.place([new], copier)
    assert finished == [False, True]
    assert where == {new: tmp_path / "photo (1).png"}
    assert _snapshot(tmp_path) == {"photo.png": b"someone else's", "photo (1).png": b"ours"}
    assert not _staging_left(tmp_path)


# The notice names a file kept under another name.


def test_a_kept_file_is_named_in_the_notice():
    notice = Notice("Converted to PNG", "photo (1).png")
    kept = [(Path("pics/photo.png"), Path("pics/photo (1).png"))]
    assert notices.with_kept(notice, kept).body == (
        "photo (1).png; photo.png was taken, kept as photo (1).png"
    )


def test_several_kept_files_name_the_first():
    kept = [(Path(f"{n}.png"), Path(f"{n} (1).png")) for n in range(3)]
    body = notices.with_kept(Notice("3 files converted to PNG", "pics"), kept).body
    assert body == "pics; 0.png was taken, kept as 0 (1).png, and 2 more"


def test_nothing_kept_leaves_the_notice():
    notice = Notice("Converted to PNG", "photo.png", tag="t")
    assert notices.with_kept(notice, []) is notice


# `convert --undoable`, which only the right-click menu passes.


@pytest.fixture
def events(monkeypatch):
    """What happened, in order: shell copies and notices."""
    happened: list[object] = []
    monkeypatch.setattr(notify, "show", lambda notice: happened.append(notice) or True)
    monkeypatch.setattr(notify, "start", lambda _notice: None)
    return happened


@pytest.fixture
def copier(monkeypatch, events):
    fake = FakeCopier(events=events)
    monkeypatch.setattr(undo, "system_copier", lambda: fake)
    return fake


def _pngs(folder, count):
    folder.mkdir(parents=True, exist_ok=True)
    paths = [folder / f"img_{i}.png" for i in range(count)]
    for path in paths:
        Image.new("RGB", (8, 8), "red").save(path)
    return paths


def test_one_file_is_placed_before_its_notice(png, copier, events):
    r = run(png, "-t", "jpg", "--notify", "--undoable")
    assert r.exit_code == 0, r.output
    assert events == ["copy", Notice("Converted to JPEG", "photo.jpg")]
    assert [staged for _s, _f, staged in copier.calls] == [["photo.jpg"]]
    assert png.with_suffix(".jpg").is_file()


def test_a_batch_is_placed_once_before_its_notice(tmp_path, copier, events):
    files = _pngs(tmp_path / "pics", 3)
    r = run(*files, "-t", "jpg", "-j", "1", "--notify", "--undoable", "--literal")
    assert r.exit_code == 0, r.output
    assert events == ["copy", Notice("3 files converted to JPEG", "pics")]
    assert [staged for _s, _f, staged in copier.calls] == [["img_0.jpg", "img_1.jpg", "img_2.jpg"]]


def test_a_batch_places_only_what_it_converted(tmp_path, copier, events):
    files = _pngs(tmp_path / "pics", 2)
    _write(tmp_path / "pics" / "img_1.jpg", b"from before")
    r = run(*files, "-t", "jpg", "-j", "1", "--notify", "--undoable", "--literal")
    assert r.exit_code == 4
    assert [staged for _s, _f, staged in copier.calls] == [["img_0.jpg"]]
    assert (tmp_path / "pics" / "img_1.jpg").read_bytes() == b"from before"
    assert [e for e in events if e == "copy"] == ["copy"]


def test_a_failed_copy_still_notifies_and_loses_nothing(png, monkeypatch, events):
    fake = FakeCopier(fail="start")
    monkeypatch.setattr(undo, "system_copier", lambda: fake)
    r = run(png, "-t", "jpg", "--notify", "--undoable")
    assert r.exit_code == 0, r.output
    assert events == [Notice("Converted to JPEG", "photo.jpg")]
    assert png.with_suffix(".jpg").is_file()
    assert not _staging_left(png.parent)


def test_a_taken_name_is_in_the_notice(png, monkeypatch, events):
    monkeypatch.setattr(undo, "system_copier", lambda: FakeCopier(fail="taken"))
    r = run(png, "-t", "jpg", "--notify", "--undoable")
    assert r.exit_code == 0, r.output
    assert events == [
        Notice("Converted to JPEG", "photo (1).jpg; photo.jpg was taken, kept as photo (1).jpg")
    ]
    assert (png.parent / "photo (1).jpg").is_file()


def test_a_taken_name_in_a_batch_is_in_the_notice(tmp_path, monkeypatch, events):
    files = _pngs(tmp_path / "pics", 2)
    monkeypatch.setattr(undo, "system_copier", lambda: FakeCopier(fail="taken"))
    r = run(*files, "-t", "jpg", "-j", "1", "--notify", "--undoable", "--literal")
    assert r.exit_code == 0, r.output
    assert events == [
        Notice(
            "2 files converted to JPEG",
            "pics; img_0.jpg was taken, kept as img_0 (1).jpg, and 1 more",
        )
    ]


@pytest.mark.parametrize("fail", ["partial", "preallocated"])
def test_a_partial_copy_is_not_called_taken(png, monkeypatch, events, fail):
    monkeypatch.setattr(undo, "system_copier", lambda: FakeCopier(fail=fail))
    r = run(png, "-t", "jpg", "--notify", "--undoable")
    assert r.exit_code == 0, r.output
    assert events == [Notice("Converted to JPEG", "photo.jpg")]


def test_terminal_runs_never_place(tmp_path, png, copier):
    assert run(png, "-t", "jpg", "--notify").exit_code == 0
    files = _pngs(tmp_path / "pics", 2)
    assert run(*files, "-t", "jpg", "-j", "1", "--notify").exit_code == 0
    assert not copier.calls


def test_overwriting_never_places(png, copier):
    _write(png.with_suffix(".jpg"), b"from before")
    assert run(png, "-t", "jpg", "--undoable", "--overwrite").exit_code == 0
    assert not copier.calls
