"""`convertlyw`, the program behind the menu. Nothing here shows a real notification or window."""

import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from cli.tests.completion.test_entry import HEAVY
from convertly_cli import app
from convertly_cli.common import notify
from convertly_cli.common.notify import Notice
from convertly_cli.completion.cache import cache_dir
from convertly_cli.convert import undo
from convertly_cli.integrate import gather, installed, windowless
from convertly_core import install_hint
from convertly_core.formats import FORMATS
from convertly_core.framework.requirements import Program
from convertly_core.install_hint import reinstall_command

_POPEN = subprocess.Popen

# A click in its own process: what would be shown, and what was loaded, goes to a file instead.
_CLICK = """
import json, sys
from pathlib import Path
from convertly_cli.integrate import gather, windowless
report = {
    "streams": [sys.stdin is None, sys.stdout is None, sys.stderr is None],
    "notices": [],
    "starts": [],
}
if sys.argv[2] == "taken":
    gather.gather = lambda name, file: []
else:
    gather.QUIET = 0.01
    from convertly_cli.common import notify
    from convertly_cli.convert import undo
    undo.system_copier = lambda: None  # never the user's undo history in Explorer
    notify.show = lambda notice: report["notices"].append([notice.title, notice.body, notice.error])
    notify.start = lambda notice: report["starts"].append([notice.title, notice.body])
if sys.argv[2] == "bare":
    sys.modules |= dict.fromkeys(HEAVY)
if sys.argv[2] == "several":
    files = sys.argv[4:]
    gather.gather = lambda name, file: files
windowless.main(sys.argv[3:5])
report["modules"] = sorted(sys.modules)
Path(sys.argv[1]).write_text(json.dumps(report), encoding="utf-8")
"""


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """A home folder of the test's own; the working directory is restored afterwards."""
    folder = tmp_path / "home"
    folder.mkdir()
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(folder))
    monkeypatch.chdir(tmp_path)
    return folder


@pytest.fixture(autouse=True)
def shown(monkeypatch):
    """The notices a click would show, instead of showing them."""
    notices: list[Notice] = []
    monkeypatch.setattr(notify, "show", lambda notice: notices.append(notice) or True)
    monkeypatch.setenv(notify.NO_WINDOW_VAR, "")  # so that what `main` sets is undone too
    monkeypatch.delenv(notify.NO_WINDOW_VAR)
    return notices


@pytest.fixture(autouse=True)
def begun(monkeypatch):
    """The start notices a click would show, instead of showing them."""
    notices: list[Notice] = []
    monkeypatch.setattr(notify, "start", notices.append)
    return notices


@pytest.fixture(autouse=True)
def started(monkeypatch):
    """The programs a click would start, as (arguments, options), instead of starting them."""
    programs = []
    # Catalog version probes must not go through the click launcher stub.
    monkeypatch.setattr(Program, "_version", lambda *_: None)
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: programs.append((argv, kw)))
    return programs


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(gather, "QUIET", 0)


@pytest.fixture
def log():
    return cache_dir() / "right-click.log"


@pytest.fixture
def gathered(monkeypatch):
    """Make `gather` return these files, whatever was clicked."""

    def give(*files):
        monkeypatch.setattr(gather, "gather", lambda _name, _file: [str(f) for f in files])

    return give


def _photo(path):
    image = pytest.importorskip("PIL.Image")
    path.parent.mkdir(parents=True, exist_ok=True)
    image.new("RGB", (8, 8), "red").save(path, "JPEG")
    return path


@pytest.fixture
def jpg(tmp_path):
    return _photo(tmp_path / "photo.jpg")


def _click(tmp_path, kind, *args, python=sys.executable, cwd=None):
    """Run `windowless.main` in a fresh process; what it reported."""
    report = tmp_path / "report.json"
    with pytest.MonkeyPatch.context() as real:
        real.setattr(subprocess, "Popen", _POPEN)
        subprocess.run(
            [python, "-c", f"HEAVY = {HEAVY!r}\n{_CLICK}", str(report), kind, *map(str, args)],
            check=True,
            timeout=120,
            cwd=cwd,
        )
    return json.loads(report.read_text(encoding="utf-8"))


def test_converts_next_to_the_original_and_says_so_once(jpg, shown):
    windowless.main(["png", str(jpg)])
    assert jpg.with_suffix(".png").is_file()
    assert shown == [Notice("Converted to PNG", "photo.png")]


def test_the_new_files_are_placed_for_undo_before_the_notice(tmp_path, jpg, monkeypatch):
    happened = []

    def copier(staging, folder):
        names = sorted(p.name for p in staging.iterdir())
        happened.append(("copy", folder, names))
        for name in names:
            (folder / name).write_bytes((staging / name).read_bytes())
        return True

    monkeypatch.setattr(undo, "system_copier", lambda: copier)
    monkeypatch.setattr(notify, "show", lambda notice: happened.append(notice.title) or True)
    windowless.main(["png", str(jpg)])
    assert happened == [("copy", tmp_path, ["photo.png"]), "Converted to PNG"]
    assert jpg.with_suffix(".png").is_file()


def test_a_click_waits_until_the_one_before_has_placed_its_files(tmp_path, jpg, shown):
    lock = cache_dir() / "clicks" / "place.lock"
    holding, wrote = threading.Event(), []

    def earlier_click():
        with gather.held(lock, limit=0) as held:
            holding.set()
            time.sleep(0.5)
            with (tmp_path / "photo.png").open("xb") as file:  # its output, placed last
                file.write(b"the earlier click's")
            wrote.append(held)

    thread = threading.Thread(target=earlier_click)
    thread.start()
    assert holding.wait(5)
    windowless.main(["png", str(jpg)])
    thread.join()
    assert wrote == [True]
    assert (tmp_path / "photo.png").read_bytes() == b"the earlier click's"
    assert [(n.error, "already exists" in n.body) for n in shown] == [(True, True)]


def test_a_lock_that_cannot_be_made_blocks_no_click(jpg, shown):
    cache_dir().mkdir(parents=True, exist_ok=True)
    (cache_dir() / "clicks").write_bytes(b"")  # a file where the folder would go
    windowless.main(["png", str(jpg)])
    assert shown == [Notice("Converted to PNG", "photo.png")]
    assert jpg.with_suffix(".png").is_file()


def test_a_terminal_run_never_waits_for_a_click(jpg):
    from cli.tests.conftest import run

    with gather.held(cache_dir() / "clicks" / "place.lock", limit=0) as held:
        assert held
        assert run(jpg, "-t", "png").exit_code == 0


def test_says_when_it_starts_then_replaces_that_with_the_result(jpg, shown, begun):
    windowless.main(["png", str(jpg)])
    assert begun == [Notice("Converting photo.jpg to PNG", jpg.parent.name)]
    assert shown == [Notice("Converted to PNG", "photo.png")]
    assert begun[0].tag
    assert begun[0].tag == shown[0].tag


@pytest.mark.parametrize("missing", [False, True])
def test_works_without_standard_streams(jpg, shown, monkeypatch, missing):
    for name in ("stdin", "stdout", "stderr"):
        monkeypatch.setattr(sys, name, None)
    if missing:
        jpg.unlink()
    windowless.main(["png", str(jpg)])
    assert [notice.error for notice in shown] == [missing]


def test_an_error_with_any_file_name_can_be_printed(tmp_path, shown, monkeypatch):
    for name in ("stdin", "stdout", "stderr"):
        monkeypatch.setattr(sys, name, None)
    photo = _photo(tmp_path / "写真.jpg")  # not in the code page of most Windows systems
    photo.with_suffix(".png").write_bytes(b"mine")
    windowless.main(["png", str(photo)])
    assert len(shown) == 1
    assert "写真.png" in shown[0].body
    assert "codec" not in shown[0].body


def test_several_files_make_one_run_and_one_notice(tmp_path, shown, gathered, monkeypatch):
    monkeypatch.setattr(os, "process_cpu_count", lambda: 1)  # convert in this process
    files = [_photo(tmp_path / "trip" / f"{n}.jpg") for n in range(3)]
    gathered(*files)
    windowless.main(["png", str(files[0])])
    assert all(file.with_suffix(".png").is_file() for file in files)
    assert shown == [Notice("3 files converted to PNG", "trip")]


def test_an_existing_output_stays_and_the_notice_names_it(jpg, shown):
    output = jpg.with_suffix(".png")
    output.write_bytes(b"mine")
    windowless.main(["png", str(jpg)])
    assert output.read_bytes() == b"mine"
    assert len(shown) == 1
    assert shown[0].error
    assert "photo.png" in shown[0].body


@pytest.mark.parametrize("name", ["gone.jpg", "gone[1].jpg", "-gone.jpg"])
def test_a_file_that_is_gone_is_named(tmp_path, shown, name):
    _photo(tmp_path / "gone1.jpg")  # what `gone[1].jpg` would match as a pattern
    windowless.main(["png", str(tmp_path / name)])
    assert len(shown) == 1
    assert shown[0].error
    assert shown[0].title == f"Could not convert {name}"
    assert not (tmp_path / "gone1.png").exists()


def test_a_file_that_is_gone_does_not_stop_the_others(tmp_path, jpg, shown, gathered, monkeypatch):
    monkeypatch.setattr(os, "process_cpu_count", lambda: 1)
    _photo(tmp_path / "gone1.jpg")
    gathered(jpg, tmp_path / "gone[1].jpg")
    windowless.main(["png", str(jpg)])
    assert jpg.with_suffix(".png").is_file()
    assert not (tmp_path / "gone1.png").exists()
    assert [notice.title for notice in shown] == ["1 of 2 files converted to PNG"]
    assert "gone[1].jpg" in shown[0].body


@pytest.mark.parametrize("name", ["-t.jpg", "--overwrite.jpg", "a[1].jpg", "a b & c.jpg"])
def test_an_odd_name_given_relative_is_still_a_file(tmp_path, shown, name):
    _photo(tmp_path / name)
    windowless.main(["png", name])  # relative to where Explorer started it, not to home
    assert (tmp_path / name).with_suffix(".png").is_file()
    assert [notice.error for notice in shown] == [False]


def test_an_error_inside_convert_gives_one_notice(jpg, shown, monkeypatch):
    def fail(*_args, **_kwargs):
        raise RuntimeError("broken inside")

    monkeypatch.setattr("convertly_cli.convert.command.core_convert", fail)
    windowless.main(["png", str(jpg)])
    assert [(n.title, n.error) for n in shown] == [("Could not convert photo.jpg", True)]
    assert "broken inside" in shown[0].body


def test_an_error_before_convert_can_notify_gives_one_notice_and_a_log(
    jpg, shown, log, monkeypatch
):
    def fail(*_args, **_kwargs):
        raise RuntimeError("broken outside")

    ended = []
    monkeypatch.setattr(app.cli, "main", fail)
    monkeypatch.setattr(app, "after_run", lambda: ended.append(True))
    windowless.main(["png", str(jpg)])
    assert shown == [
        Notice("Could not convert photo.jpg", "unexpected error: broken outside", error=True)
    ]
    assert ended == [True]
    text = log.read_text(encoding="utf-8")
    assert "Traceback" in text
    assert "broken outside" in text


def test_an_app_that_cannot_be_imported_is_a_notice(jpg, shown, monkeypatch):
    monkeypatch.setitem(sys.modules, "convertly_cli.app", None)
    monkeypatch.delattr("convertly_cli.app")
    windowless.main(["png", str(jpg)])
    assert [(n.title, n.error) for n in shown] == [("Could not convert photo.jpg", True)]


@pytest.mark.slow
def test_a_missing_package_is_a_notice_with_the_repair(tmp_path, jpg):
    """In a process where no third-party package can be imported."""
    report = _click(tmp_path, "bare", "png", jpg)
    [[title, body, error]] = report["notices"]
    assert title == "Could not convert photo.jpg"
    package = body.removeprefix("the Python package '").partition("'")[0]
    assert package in HEAVY
    assert body == (
        f"the Python package '{package}' is missing. Reinstall convertly: {reinstall_command()}"
    )
    assert error


def test_the_repair_fits_the_installer(tmp_path, jpg, shown, monkeypatch):
    def fail(*_args):
        raise ModuleNotFoundError("No module named 'rich.live'", name="rich.live")

    monkeypatch.setattr(windowless, "_convert", fail)
    monkeypatch.setattr(install_hint, "editable_source", lambda _dist: None)
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    (tmp_path / "uv-receipt.toml").touch()
    windowless.main(["png", str(jpg)])
    [notice] = shown
    assert notice.body == (
        "the Python package 'rich' is missing. "
        "Reinstall convertly: uv tool install --reinstall convertly-cli"
    )


def test_after_run_follows_a_conversion(jpg, monkeypatch):
    ended = []
    monkeypatch.setattr(app, "after_run", lambda: ended.append(jpg.with_suffix(".png").is_file()))
    windowless.main(["png", str(jpg)])
    assert ended == [True]


@pytest.mark.parametrize("args", [[], ["png"], ["--pick"], ["png", "a.jpg", "b.jpg"]])
def test_wrong_arguments_are_a_notice(args, shown, started, begun):
    windowless.main(args)
    assert [notice.error for notice in shown] == [True]
    assert not started
    assert not begun


@pytest.mark.parametrize(
    "target", ["", ".", "..", r"..\x", "../x", "--overwrite", "pick-format", "é"]
)
def test_a_target_that_is_no_format_name_is_a_notice(target, jpg, shown, monkeypatch):
    def refuse(*_args):
        raise AssertionError("the target was used as a folder name")

    monkeypatch.setattr(gather, "gather", refuse)
    windowless.main([target, str(jpg)])
    assert [(n.title, n.error) for n in shown] == [("Could not convert photo.jpg", True)]
    assert "not a format" in shown[0].body


@pytest.mark.parametrize("target", FORMATS)
def test_every_format_of_core_is_a_target(target, jpg, shown, monkeypatch):
    names = []
    monkeypatch.setattr(gather, "gather", lambda name, _file: names.append(name) or [])
    windowless.main([target, str(jpg)])
    assert names == [target]
    assert not shown


def test_an_unknown_format_is_a_notice(jpg, shown, begun):
    windowless.main(["nosuchformat", str(jpg)])
    assert [notice.error for notice in shown] == [True]
    assert not begun
    assert "nosuchformat" in shown[0].body


def test_runs_from_home_and_marks_that_nobody_sees_a_window(jpg, home):
    windowless.main(["png", str(jpg)])
    assert Path.cwd() == home
    assert notify.NO_WINDOW_VAR in os.environ


def test_an_unreachable_home_is_one_notice_for_the_whole_click(tmp_path, shown, monkeypatch):
    files = [str(tmp_path / f"{n}.jpg") for n in range(3)]
    results = iter([files, [], []])  # the first process of the click gets every file
    monkeypatch.setattr(gather, "gather", lambda _name, _file: next(results))
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(tmp_path / "gone"))
    for file in files:
        windowless.main(["png", file])
    assert [(n.title, n.error) for n in shown] == [("Could not convert 3 files", True)]


def test_logs_to_the_cache_folder(jpg, log):
    windowless.main(["png", str(jpg)])
    assert log == installed.log_path()
    assert "photo.jpg" in log.read_text(encoding="utf-8")


@pytest.mark.parametrize(("size", "kept"), [(1_000_000, True), (1_000_001, False)])
def test_the_log_starts_again_once_it_passes_1_mb(jpg, log, size, kept):
    log.parent.mkdir(parents=True)
    log.write_bytes(b"x" * size)
    windowless.main(["png", str(jpg)])
    text = log.read_bytes()
    assert text.startswith(b"xxx") is kept
    assert b"photo.jpg" in text


def test_a_log_that_cannot_be_opened_blocks_nothing(jpg, log, shown):
    log.mkdir(parents=True)
    windowless.main(["png", str(jpg)])
    assert shown == [Notice("Converted to PNG", "photo.png")]


def test_an_error_is_shown_even_when_it_cannot_be_logged(log, shown):
    log.mkdir(parents=True)
    windowless.main([])
    assert [notice.error for notice in shown] == [True]


def test_pick_starts_one_console_with_every_file(tmp_path, jpg, shown, started, gathered):
    files = [str(jpg), str(tmp_path / "写真 [1].jpg"), "C:\\lone \udce9.jpg"]
    gathered(*files)
    windowless.main(["--pick", str(jpg)])
    assert not shown
    [(argv, options)] = started
    listed = Path(argv[-1])
    assert json.loads(listed.read_text(encoding="utf-8")) == files
    listed.unlink()
    assert argv[argv.index("-m") + 1] == "convertly_cli.integrate.console"
    assert Path(argv[0]).parent == Path(sys.executable).parent
    if sys.platform == "win32":
        assert Path(argv[0]).name == "python.exe"
        assert options["creationflags"] == subprocess.CREATE_NEW_CONSOLE


def test_pick_gathers_apart_from_every_format(jpg, monkeypatch, started):
    names = []
    monkeypatch.setattr(gather, "gather", lambda name, _file: names.append(name) or [])
    windowless.main(["--pick", str(jpg)])
    windowless.main(["png", str(jpg)])
    assert not names[0].isalnum()
    assert names[1] == "png"
    assert not started


def test_a_console_that_cannot_start_is_a_notice(tmp_path, jpg, shown, monkeypatch):
    def fail(*_args, **_kwargs):
        raise FileNotFoundError("python.exe")

    monkeypatch.setattr(subprocess, "Popen", fail)
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(temp))
    windowless.main(["--pick", str(jpg)])
    assert [(n.title, n.error) for n in shown] == [("Could not convert photo.jpg", True)]
    assert "window" in shown[0].body
    assert not list(temp.iterdir())


@pytest.mark.slow
def test_a_convertly_toml_next_to_the_file_has_no_effect(tmp_path, jpg):
    (tmp_path / "convertly.toml").write_text("max_input_size = 1\n")
    (tmp_path / ".env").write_text("CONVERTLY_MAX_INPUT_SIZE=1\n")
    report = _click(tmp_path, "one", "png", jpg, cwd=tmp_path)
    assert report["notices"] == [["Converted to PNG", "photo.png", False]]


@pytest.mark.slow
def test_a_process_whose_file_was_taken_loads_nothing(tmp_path, jpg, log):
    report = _click(tmp_path, "taken", "png", jpg)
    assert "convertly_cli.app" not in report["modules"]
    assert not {*HEAVY, "logging"} & {name.partition(".")[0] for name in report["modules"]}
    assert not jpg.with_suffix(".png").exists()
    assert not log.exists()


@pytest.mark.slow
@pytest.mark.skipif(sys.platform != "win32", reason="pythonw.exe")
def test_several_files_convert_in_a_real_windowless_process(tmp_path):
    files = [_photo(tmp_path / "trip" / f"{n}.jpg") for n in range(4)]
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    report = _click(tmp_path, "several", "png", *files, python=pythonw)
    assert report["streams"] == [True, True, True]
    assert report["notices"] == [["4 files converted to PNG", "trip", False]]
    assert report["starts"] == [["Converting 4 files to PNG", "trip"]]
    assert all(file.with_suffix(".png").is_file() for file in files)
    if (os.process_cpu_count() or 1) > 1:
        assert "multiprocessing.managers" in report["modules"]


# `--choose`: the macOS Quick Action. `osascript` is faked; the conversion is real.


@dataclass
class _Answer:
    """What the fake `osascript` does: print, exit, or fail to start."""

    stdout: str = "PNG\n"
    status: int = 0
    stderr: str = ""
    error: OSError | None = None


@pytest.fixture
def listed(monkeypatch):
    """Answer `osascript` as `_Answer` says; records each argv."""
    calls: list[list[str]] = []
    answer = _Answer()
    run = subprocess.run

    def fake(argv, **kwargs):
        if argv[0] != "osascript":
            return run(argv, **kwargs)
        calls.append(argv)
        if answer.error is not None:
            raise answer.error
        return subprocess.CompletedProcess(argv, answer.status, answer.stdout, answer.stderr)

    monkeypatch.setattr(subprocess, "run", fake)
    return calls, answer


def _shown_list(argv):
    """The prompt and the items of the list, which come after the script's `-e` lines."""
    script_end = max(i for i, part in enumerate(argv) if part == "-e") + 2
    return argv[1:script_end], argv[script_end], argv[script_end + 1 :]


def test_choose_converts_every_file_with_the_picked_format(tmp_path, shown, listed):
    calls, _ = listed
    first, second = _photo(tmp_path / "a.jpg"), _photo(tmp_path / "b.jpg")
    windowless.main(["--choose", str(first), str(second)])
    (argv,) = calls
    _, prompt, items = _shown_list(argv)
    assert prompt == "Convert 2 files to:"
    assert "PNG" in items
    assert "JPEG" not in items
    assert (tmp_path / "a.png").is_file()
    assert (tmp_path / "b.png").is_file()
    assert [n.error for n in shown] == [False]


@pytest.mark.usefixtures("listed")
def test_choose_never_asks_for_undo(jpg, monkeypatch):
    runs = []
    monkeypatch.setattr(windowless, "_convert", lambda *a, **kw: runs.append((a, kw)))
    windowless.main(["--choose", str(jpg)])
    assert runs == [(([str(jpg)], "png"), {"undoable": False})]


def test_choose_with_one_file_is_not_a_target(jpg, listed):
    calls, _ = listed
    windowless.main(["--choose", str(jpg)])
    assert _shown_list(calls[0])[1] == "Convert photo.jpg to:"
    assert (jpg.parent / "photo.png").is_file()


def test_choose_passes_odd_names_as_data(tmp_path, shown, listed):
    calls, _ = listed
    name = "-a b'c$x é.jpg" if sys.platform == "win32" else "-a b'c\"$x é.jpg"
    photo = _photo(tmp_path / name)
    windowless.main(["--choose", name])  # relative, with a leading `-`
    script, prompt, _ = _shown_list(calls[0])
    assert prompt == f"Convert {name} to:"
    assert not any(name in line for line in script)
    assert photo.with_suffix(".png").is_file()
    assert [n.error for n in shown] == [False]


def test_cancel_is_quiet(jpg, shown, begun, listed):
    _, answer = listed
    answer.stdout = ""
    windowless.main(["--choose", str(jpg)])
    assert (shown, begun) == ([], [])
    assert not (jpg.parent / "photo.png").exists()


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ({"status": 1, "stderr": "execution error: boom (-1)\n"}, "execution error: boom (-1)"),
        ({"status": 1, "stderr": ""}, "osascript exited with status 1"),
        ({"error": FileNotFoundError(2, "No such file", "osascript")}, "[Errno 2] No such file"),
    ],
    ids=["fails", "fails-silently", "missing"],
)
def test_a_list_that_cannot_open_is_one_error_notice(jpg, shown, listed, answer, reason):
    for name, value in answer.items():
        setattr(listed[1], name, value)
    windowless.main(["--choose", str(jpg)])
    (notice,) = shown
    assert (notice.title, notice.error) == ("Could not convert photo.jpg", True)
    assert notice.body.startswith(f"could not show the list of formats: {reason}")


def test_an_unknown_answer_is_an_error_not_a_cancel(jpg, shown, listed):
    listed[1].stdout = "Nonsense\n"
    windowless.main(["--choose", str(jpg)])
    (notice,) = shown
    assert notice.body == "the list returned an unknown format: Nonsense"


def test_an_unconvertible_file_is_named(tmp_path, jpg, shown, listed):
    notes = tmp_path / "notes.xyz"
    notes.write_bytes(b"\x00\x01 not a format")
    windowless.main(["--choose", str(jpg), str(notes)])
    (notice,) = shown
    assert (notice.title, notice.error) == ("Could not convert 2 files", True)
    assert "notes.xyz" in notice.body
    assert listed[0] == []


def test_an_unreadable_file_is_named(tmp_path, jpg, shown, listed):
    windowless.main(["--choose", str(jpg), str(tmp_path / "gone.jpg")])
    (notice,) = shown
    assert notice.body.startswith("cannot read gone.jpg: ")
    assert listed[0] == []


@pytest.mark.usefixtures("listed")
def test_no_common_format_is_one_error_notice(tmp_path, jpg, shown, monkeypatch):
    from convertly_cli.integrate import menu

    real = menu.common_entries
    monkeypatch.setattr(
        menu,
        "common_entries",
        lambda sources, rows=None: () if len(sources) > 1 else real(sources, rows),
    )
    windowless.main(["--choose", str(jpg), str(_photo(tmp_path / "b.jpg"))])
    (notice,) = shown
    assert notice.body == "these files have no format in common"


def test_homebrew_folders_are_added_on_macos(tmp_path, monkeypatch):
    brew, ports, absent = tmp_path / "brew", tmp_path / "ports", tmp_path / "absent"
    brew.mkdir()
    ports.mkdir()
    monkeypatch.setattr(windowless, "HOMEBREW_PATHS", (str(brew), str(absent), str(ports)))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("PATH", os.pathsep.join(["/usr/bin", str(ports)]))
    windowless._extend_path()
    assert os.environ["PATH"] == os.pathsep.join(["/usr/bin", str(ports), str(brew)])


def test_path_stays_as_it_is_elsewhere(tmp_path, monkeypatch):
    monkeypatch.setattr(windowless, "HOMEBREW_PATHS", (str(tmp_path),))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("PATH", "/usr/bin")
    windowless._extend_path()
    assert os.environ["PATH"] == "/usr/bin"
