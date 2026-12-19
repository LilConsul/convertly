import json
import subprocess
from pathlib import Path

import pytest

from cli.tests.conftest import run, run_main
from convertly_cli.clip import clipboard
from convertly_cli.common import powershell

Image = pytest.importorskip("PIL.Image")


class FakeClipboard:
    """Holds what was copied, and what `clip` put there: (path, its bytes, as_image)."""

    def __init__(self):
        self.copied = Image.new("RGBA", (40, 20), (255, 0, 0, 128))
        self.written = []
        self.error = None

    def write(self, path, *, as_image):
        if self.error is not None:
            raise self.error
        self.written.append((path, path.read_bytes(), as_image))


@pytest.fixture
def board(monkeypatch):
    fake = FakeClipboard()
    monkeypatch.setattr(clipboard, "supported", lambda: True)
    monkeypatch.setattr(clipboard, "_grab", lambda: fake.copied)
    monkeypatch.setattr(clipboard, "write", fake.write)
    return fake


@pytest.fixture
def kept(tmp_path):
    return tmp_path / "cache" / "clip"


def files(folder):
    return [p.name for p in folder.rglob("*") if p.is_file()]


def test_a_png_goes_back_as_the_same_image(board, tmp_path):
    r = run("clip", "-t", "png")
    assert r.exit_code == 0, r.output
    ((_, data, as_image),) = board.written
    assert as_image
    result = tmp_path / "result.png"
    result.write_bytes(data)
    with Image.open(result) as image:
        assert image.convert("RGBA").tobytes() == board.copied.tobytes()
    assert "as an image" in r.stderr


def test_another_format_goes_back_as_a_file(board, kept):
    r = run("clip", "-t", "jpg", "--quality", "50")
    assert r.exit_code == 0, r.output
    ((path, _, as_image),) = board.written
    assert (path.name, as_image, path.exists()) == ("clipboard.jpg", False, True)
    assert files(kept) == ["clipboard.jpg"]
    assert "clipboard.png -> clipboard.jpg" in r.stdout
    assert "as a file" in r.stderr


@pytest.mark.usefixtures("board")
def test_the_next_result_replaces_the_last(kept):
    assert run("clip", "-t", "jpg").exit_code == 0
    assert run("clip", "-t", "bmp").exit_code == 0
    assert files(kept) == ["clipboard.bmp"]


def test_a_failed_run_keeps_the_last_result_and_the_clipboard(board, kept):
    assert run("clip", "-t", "jpg").exit_code == 0
    board.copied = None
    r = run("clip", "-t", "png")
    assert r.exit_code == 3
    assert "no image on the clipboard" in r.stderr
    assert len(board.written) == 1
    assert files(kept) == ["clipboard.jpg"]


@pytest.mark.parametrize("target", ["png", "jpg"])
def test_open_shows_the_result(board, monkeypatch, target):
    opened = []
    monkeypatch.setattr("click.launch", lambda path: opened.append((path, Path(path).is_file())))
    assert run("clip", "-t", target, "--open").exit_code == 0
    assert opened == [(str(board.written[0][0]), True)]
    board.copied = None
    assert run("clip", "-t", target, "--open").exit_code == 3
    assert len(opened) == 1


@pytest.fixture
def here(tmp_path, monkeypatch):
    folder = tmp_path / "here"
    folder.mkdir()
    monkeypatch.chdir(folder)
    return folder


@pytest.mark.parametrize(
    ("args", "name"),
    [
        (["-o", "out"], "out/clipboard.jpg"),
        (["-o", "."], "clipboard.jpg"),
        (["--name", "shot"], "shot.jpg"),
        (["--name", "shot", "-o", "out"], "out/shot.jpg"),
    ],
)
def test_the_result_is_saved_and_copied(board, kept, here, args, name):
    assert run("clip", "-t", "png").exit_code == 0
    r = run("clip", "-t", "jpg", *args)
    assert r.exit_code == 0, r.output
    path, data, as_image = board.written[-1]
    assert (path, as_image) == (here / name, False)
    assert path.read_bytes() == data
    assert files(kept) == []


def test_a_saved_png_still_goes_back_as_an_image(board, here):
    assert run("clip", "-t", "png", "--name", "shot").exit_code == 0
    assert board.written[0][2]
    assert files(here) == ["shot.png"]


def test_an_existing_file_needs_overwrite(board, kept, here):
    assert run("clip", "-t", "jpg").exit_code == 0
    (here / "shot.jpg").write_bytes(b"mine")
    r = run("clip", "-t", "jpg", "--name", "shot")
    assert r.exit_code == 3
    assert "--overwrite" in r.stderr
    assert (here / "shot.jpg").read_bytes() == b"mine"
    assert len(board.written) == 1
    assert files(kept) == ["clipboard.jpg"]
    assert run("clip", "-t", "jpg", "--name", "shot", "--overwrite").exit_code == 0
    assert (here / "shot.jpg").read_bytes() != b"mine"


def test_a_name_is_not_a_path(board, here):
    assert run("clip", "-t", "jpg", "--name", "../shot").exit_code == 2
    assert board.written == []
    assert files(here) == []


def test_a_saved_result_survives_a_failed_copy(board, here):
    board.error = clipboard.ClipboardError("cannot put the result on the clipboard")
    r = run("clip", "-t", "jpg", "--name", "shot")
    assert r.exit_code == 1
    assert "It is saved as" in r.stderr
    assert files(here) == ["shot.jpg"]


def test_a_failed_copy_is_one_error(board, kept):
    board.error = clipboard.ClipboardError("cannot put the result on the clipboard")
    r = run("clip", "-t", "jpg")
    assert r.exit_code == 1
    assert "cannot put the result on the clipboard" in r.stderr
    assert files(kept) == []


def test_a_copied_file_says_how_to_convert_it(board):
    board.copied = ["C:/photo.png"]
    r = run("clip", "-t", "png")
    assert r.exit_code == 3
    assert "convertly FILE" in r.stderr


@pytest.mark.usefixtures("board")
def test_a_clipboard_that_cannot_be_read(monkeypatch):
    def busy():
        raise OSError("busy")

    monkeypatch.setattr(clipboard, "_grab", busy)
    assert "cannot read the clipboard: busy" in run("clip", "-t", "png").stderr


@pytest.mark.parametrize(
    ("args", "said"),
    [
        (["-t", "nope"], "unknown format 'nope'"),
        (["-t", "jpg", "--qualty", "8"], "--quality"),
        (["-t", "jpg", "photo.png"], "photo.png"),
        (["photo.png"], "photo.png"),
        ([], "--to needs a format"),
    ],
)
def test_usage_errors(board, args, said):
    r = run_main("clip", *args)
    assert r.exit_code == 2
    assert said in r.stderr
    assert board.written == []


@pytest.mark.usefixtures("board")
def test_json():
    body = json.loads(run("clip", "-t", "jpg", "--json").stdout)
    assert body["target_format"] == "jpg"
    assert body["output"].endswith("clipboard.jpg")


def test_help_lists_the_converters_options():
    assert "Image options" in run("clip", "-t", "jpg", "--help").stdout


def test_other_systems_are_a_usage_error(monkeypatch):
    monkeypatch.setattr(clipboard, "supported", lambda: False)
    r = run("clip", "-t", "png")
    assert r.exit_code == 2
    assert "only on Windows and macOS" in r.stderr


def test_the_path_is_data_on_windows(tmp_path):
    path = tmp_path / "a'$(x).png"
    argv, env = clipboard.command_for(path, "win32", as_image=True)
    assert argv == powershell.command("convertly_cli.clip", "copy.ps1")
    assert env == {"CONVERTLY_PATH": str(path), "CONVERTLY_AS_IMAGE": "1"}
    assert clipboard.command_for(path, "win32", as_image=False)[1]["CONVERTLY_AS_IMAGE"] == ""


def test_the_path_is_data_on_macos(tmp_path):
    path = tmp_path / 'a"b.png'
    argv, env = clipboard.command_for(path, "darwin", as_image=False)
    assert (argv[0], argv[-1], env) == ("osascript", str(path), {})
    assert not any('a"b' in part for part in argv[:-1])
    image, _ = clipboard.command_for(path, "darwin", as_image=True)
    assert any("PNGf" in part for part in image)


@pytest.mark.parametrize(
    "outcome", [OSError("no such program"), subprocess.TimeoutExpired("x", 1), 1]
)
def test_a_program_that_fails(tmp_path, monkeypatch, outcome):
    def fail(argv, _env):
        if isinstance(outcome, Exception):
            raise outcome
        return subprocess.CompletedProcess(argv, outcome, b"", b"why")

    monkeypatch.setattr(clipboard, "_run", fail)
    with pytest.raises(clipboard.ClipboardError, match="cannot put the result"):
        clipboard.write(tmp_path / "a.png", as_image=True)
