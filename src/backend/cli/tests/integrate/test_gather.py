"""One right-click starts one process per file: one of them gets every file, each exactly once."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from cli.tests.completion.test_entry import HEAVY
from convertly_cli.completion.cache import cache_dir
from convertly_cli.integrate import gather

CLICKS = 20

# Says it is ready, waits for the parent's word, so every process hands over at the same moment.
_CLICK = """
import json, sys
from convertly_cli.integrate import gather
gather.QUIET = float(sys.argv[1])
gather.LIMIT = 60
print("ready", flush=True)
sys.stdin.readline()
print(json.dumps(gather.gather("png", sys.argv[2])))
"""

# Holds the lock until told to die, then dies without any cleanup.
_HOLDER = """
import os, signal, sys
from pathlib import Path
from convertly_cli.integrate import gather
folder = Path(sys.argv[1])
gather.hand_over(folder, "from the dead")
with gather._try_lock(folder) as locked:
    print(locked, flush=True)
    sys.stdin.readline()
    os.kill(os.getpid(), signal.SIGTERM)
"""


def _start(code, *args):
    return subprocess.Popen(
        [sys.executable, "-c", code, *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )


def _click_together(quiet):
    """What each of the processes was given to convert."""
    processes = [_start(_CLICK, str(quiet), f"photo {n}.jpg") for n in range(CLICKS)]
    try:
        for process in processes:
            assert process.stdout.readline().strip() == "ready"
        for process in processes:
            process.stdin.write("go\n")
            process.stdin.flush()
        return [json.loads(process.communicate(timeout=120)[0]) for process in processes]
    finally:
        for process in processes:
            process.kill()
            process.communicate()


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "png"


@pytest.fixture
def fast(monkeypatch):
    """`gather` without its real waiting times."""
    monkeypatch.setattr(gather, "QUIET", 0.01)
    monkeypatch.setattr(gather, "LIMIT", 0.2)
    monkeypatch.setattr(gather, "RETRY", 0.1, raising=False)


def _collect(folder):
    return gather.collect(folder, quiet=0.01, limit=0.2)


def _spooled(folder):
    return list(folder.glob("*.path"))


@pytest.mark.slow
# Without a quiet time the lock changes hands all the time, which is where a file could get lost.
@pytest.mark.parametrize("quiet", [0, 0.02])
def test_processes_share_the_files_and_each_file_goes_to_one(quiet):
    results = _click_together(quiet)
    files = [file for result in results for file in result]
    assert sorted(files) == sorted(f"photo {n}.jpg" for n in range(CLICKS))
    assert not _spooled(cache_dir() / "clicks" / "png")


@pytest.mark.slow
def test_one_process_gets_every_file_of_a_click():
    results = [result for result in _click_together(2) if result]
    assert [len(result) for result in results] == [CLICKS]


@pytest.mark.slow
def test_a_process_killed_with_the_lock_blocks_nobody(folder):
    holder = _start(_HOLDER, str(folder))
    try:
        assert holder.stdout.readline().strip() == "True"
        assert _collect(folder) == []  # the holder is alive: the files are its own
        holder.communicate("die\n", timeout=60)
    finally:
        holder.kill()
        holder.wait()
    gather.hand_over(folder, "next.jpg")
    assert _collect(folder) == ["from the dead", "next.jpg"]


@pytest.mark.slow
def test_import_loads_nothing_heavy():
    code = "import sys, convertly_cli.integrate.gather; print(*sys.modules)"
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    loaded = {module.split(".")[0] for module in run.stdout.split()}
    assert "convertly_cli" in loaded
    assert not loaded & {*HEAVY, "logging"}


def test_files_come_in_arrival_order(folder):
    names = ["c.jpg", "a.jpg", "b.jpg"]
    for name in names:
        gather.hand_over(folder, name)
    assert _collect(folder) == names
    assert _collect(folder) == []


@pytest.mark.usefixtures("fast")
def test_two_targets_never_mix():
    gather.hand_over(cache_dir() / "clicks" / "png", "to-png.jpg")
    assert gather.gather("webp", "to-webp.jpg") == ["to-webp.jpg"]
    assert gather.gather("png", "also-to-png.jpg") == ["to-png.jpg", "also-to-png.jpg"]


def test_a_path_left_by_an_old_crash_is_dropped(folder):
    gather.hand_over(folder, "old.jpg")
    [old] = _spooled(folder)
    minute_ago = time.time() - 61
    os.utime(old, (minute_ago, minute_ago))
    gather.hand_over(folder, "new.jpg")
    assert _collect(folder) == ["new.jpg"]
    assert not _spooled(folder)


def test_a_file_is_converted_alone_when_the_folder_cannot_be_written():
    cache_dir().mkdir(parents=True)
    (cache_dir() / "clicks").write_text("not a folder")
    assert gather.gather("png", "photo.jpg") == ["photo.jpg"]


@pytest.mark.usefixtures("fast")
def test_a_failed_hand_over_leaves_nothing_behind(monkeypatch):
    def refuse(self, target):
        raise PermissionError(f"in use: {self} -> {target}")

    monkeypatch.setattr(Path, "replace", refuse)
    assert gather.gather("png", "photo.jpg") == ["photo.jpg"]
    assert list((cache_dir() / "clicks" / "png").iterdir()) == []


@pytest.mark.parametrize("name", ["żółć i spacja.jpg", "lone \udcff surrogate.jpg"])
def test_any_file_name_survives(name):
    file = str(Path("C:/My photos") / name)
    assert gather.gather("png", file) == [file]


@pytest.mark.parametrize("after", [True, False], ids=["after release", "before release"])
def test_a_file_that_arrives_around_the_release_is_collected(folder, monkeypatch, after):
    release = gather._release
    late = ["late.jpg"]

    def release_and_arrive(fd):
        if after:
            release(fd)
        while late:
            gather.hand_over(folder, late.pop())
        if not after:
            release(fd)

    monkeypatch.setattr(gather, "_release", release_and_arrive)
    gather.hand_over(folder, "first.jpg")
    assert _collect(folder) == ["first.jpg", "late.jpg"]


@pytest.mark.usefixtures("fast")
def test_a_broken_lock_still_converts_the_own_file():
    folder = cache_dir() / "clicks" / "png"
    (folder / gather.LOCK_NAME).mkdir(parents=True)
    assert gather.gather("png", "photo.jpg") == ["photo.jpg"]
    assert not _spooled(folder)  # nobody converts it again


@pytest.mark.usefixtures("fast")
def test_a_broken_lock_does_not_repeat_a_file_another_process_took(monkeypatch):
    folder = cache_dir() / "clicks" / "png"

    def taken_elsewhere(_fd):
        for path in _spooled(folder):
            path.unlink()
        raise OSError("no locks here")

    monkeypatch.setattr(gather, "_acquire", taken_elsewhere)
    assert gather.gather("png", "photo.jpg") == []


@pytest.mark.usefixtures("fast")
def test_files_already_taken_survive_a_later_error(monkeypatch):
    gather.hand_over(cache_dir() / "clicks" / "png", "other.jpg")
    release = gather._release

    def release_and_fail(fd):
        release(fd)
        raise OSError("gone")

    monkeypatch.setattr(gather, "_release", release_and_fail)
    assert gather.gather("png", "photo.jpg") == ["other.jpg", "photo.jpg"]


def _refuse_delete(monkeypatch, refuses):
    """Make deleting fail while `refuses(path)`, as Windows does when a scanner has the file open."""
    unlink = Path.unlink

    def guarded(self, *, missing_ok=False):
        if refuses(self):
            raise PermissionError(f"in use: {self}")
        unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", guarded)


def test_a_file_busy_for_a_moment_is_taken_once(folder, monkeypatch):
    gather.hand_over(folder, "photo.jpg")
    busy = [True, True]
    _refuse_delete(monkeypatch, lambda _path: bool(busy) and busy.pop())
    assert gather.collect(folder, quiet=0.01, limit=60) == ["photo.jpg"]
    assert not _spooled(folder)


@pytest.mark.usefixtures("fast")
def test_the_own_file_is_converted_even_if_it_stays_busy(monkeypatch):
    _refuse_delete(monkeypatch, lambda _path: True)
    assert gather.gather("png", "photo.jpg") == ["photo.jpg"]


def test_a_file_busy_once_after_the_deadline_is_taken(folder, monkeypatch):
    release = gather._release
    late = ["late.jpg"]
    busy = []

    def arrive_and_release(fd):
        while late:
            gather.hand_over(folder, late.pop())
            busy.append(True)
        release(fd)

    monkeypatch.setattr(gather, "_release", arrive_and_release)
    _refuse_delete(monkeypatch, lambda _path: bool(busy) and busy.pop())
    gather.hand_over(folder, "first.jpg")
    assert gather.collect(folder, quiet=0.01, limit=0) == ["first.jpg", "late.jpg"]
    assert not busy  # it was refused once
    assert not _spooled(folder)


@pytest.mark.usefixtures("fast")
def test_a_file_that_cannot_be_deleted_is_returned_once(monkeypatch):
    folder = cache_dir() / "clicks" / "png"
    gather.hand_over(folder, "stuck.jpg")
    [stuck] = _spooled(folder)
    _refuse_delete(monkeypatch, lambda path: path == stuck)
    assert sorted(gather.gather("png", "photo.jpg")) == ["photo.jpg", "stuck.jpg"]


def _refuse_read(monkeypatch, refused):
    read_bytes = Path.read_bytes

    def guarded(self):
        if self.name == refused.name:
            raise PermissionError(f"in use: {self}")
        return read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", guarded)


@pytest.mark.usefixtures("fast")
def test_a_file_that_cannot_be_read_is_logged(monkeypatch, caplog):
    folder = cache_dir() / "clicks" / "png"
    gather.hand_over(folder, "unreadable.jpg")
    [unreadable] = _spooled(folder)
    _refuse_read(monkeypatch, unreadable)
    assert gather.gather("png", "photo.jpg") == ["photo.jpg"]
    [record] = caplog.records
    assert record.levelname == "WARNING"
    assert unreadable.name in record.getMessage()


@pytest.mark.usefixtures("fast")
def test_the_own_file_is_converted_even_if_its_spool_file_cannot_be_read(monkeypatch):
    def refuse(self):
        raise PermissionError(f"in use: {self}")

    monkeypatch.setattr(Path, "read_bytes", refuse)
    assert gather.gather("png", "photo.jpg") == ["photo.jpg"]


@pytest.mark.usefixtures("fast")
@pytest.mark.parametrize("deletable", [True, False])
def test_a_broken_spool_file_is_dropped(monkeypatch, deletable):
    folder = cache_dir() / "clicks" / "png"
    gather.hand_over(folder, "broken.jpg")
    [broken] = _spooled(folder)
    broken.write_bytes(b"\xff\xfe broken")
    _refuse_delete(monkeypatch, lambda path: path == broken and not deletable)
    assert gather.gather("png", "photo.jpg") == ["photo.jpg"]
    assert broken.exists() is not deletable
