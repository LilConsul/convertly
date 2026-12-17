import json
from pathlib import Path, PurePosixPath, PureWindowsPath
from unittest.mock import Mock

import pytest

import convertly_cli.convert.runner as runner_mod
from cli.tests.conftest import run, run_main
from convertly_cli.common import notify
from convertly_cli.common.notify import Notice
from convertly_cli.convert import notices
from convertly_core.engine import BatchInput, ItemFinished, plan_batch

Image = pytest.importorskip("PIL.Image")


def test_converted():
    assert notices.converted(Path("a/photo.png"), "png") == Notice("Converted to PNG", "photo.png")


def test_converted_names_an_alias_by_its_format():
    assert notices.converted(Path("photo.jpg"), "jpeg").title == "Converted to JPEG"


def test_failed():
    assert notices.failed("photo.jpg", "bad data") == Notice(
        "Could not convert photo.jpg", "bad data", error=True
    )


@pytest.mark.parametrize(
    ("folder", "message", "body"),
    [
        (
            PureWindowsPath(r"C:\Users\me\pics"),
            r"C:\Users\me\pics\photo.png already exists",
            "photo.png already exists",
        ),
        (
            PureWindowsPath(r"C:\Users\me\pics"),
            r"C:/Users/me/pics/gone.jpg not found. Did you mean: C:\Users\me\pics\b.jpg?",
            "gone.jpg not found. Did you mean: b.jpg?",
        ),
        (
            PureWindowsPath(r"\\server\my pics"),
            r"Could not write \\server\my pics\a.png: Access is denied",
            "Could not write a.png: Access is denied",
        ),
        (
            PureWindowsPath(r"C:\pics"),
            r"[WinError 5] Access is denied: 'C:\\pics\\a.png'",
            "[WinError 5] Access is denied: 'a.png'",
        ),
        (PureWindowsPath("C:\\"), r"C:\a.png already exists", "a.png already exists"),
        (
            PurePosixPath("/home/me/pics"),
            "/home/me/pics/gone.jpg not found. Did you mean: /home/me/pics/b.jpg?",
            "gone.jpg not found. Did you mean: b.jpg?",
        ),
        (PurePosixPath("pics"), "./pics/a.png already exists", "a.png already exists"),
        (PurePosixPath(), "./a.png not found", "a.png not found"),
        (PurePosixPath("/"), "/a.png already exists", "a.png already exists"),
        (PurePosixPath("pics"), "/my/pics/a.png, ../pics/a.png", "/my/pics/a.png, ../pics/a.png"),
    ],
)
def test_failed_shows_file_names_only(folder, message, body):
    assert notices.failed("photo.jpg", message, [folder]).body == body


def test_the_deepest_folder_goes_first():
    folders = [PurePosixPath("/a"), PurePosixPath("/a/b")]
    assert notices.failed("x", "/a/b/x.png and /a/y.png", folders).body == "x.png and y.png"


def test_skipped():
    assert notices.skipped("photo.jpg", "photo.png exists") == Notice(
        "Nothing converted", "photo.jpg: photo.png exists"
    )


def test_starting_one_file(tmp_path):
    photo = tmp_path / "pics" / "photo.jpg"
    assert notices.starting([photo], "png", [photo.parent]) == Notice(
        "Converting photo.jpg to PNG", "pics"
    )


def test_starting_several_files(tmp_path):
    files = [tmp_path / "pics" / f"{n}.jpg" for n in range(10)]
    assert notices.starting(files, "jpeg", [tmp_path / "pics"]) == Notice(
        "Converting 10 files to JPEG", "pics"
    )


def test_starting_in_several_folders(tmp_path):
    files = [tmp_path / "one" / "a.jpg", tmp_path / "two" / "b.jpg"]
    folders = [file.parent for file in files]
    assert notices.starting(files, "png", folders).body == "in several folders"


def test_starting_names_a_relative_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert notices.starting([Path("photo.jpg")], "png", [Path()]).body == tmp_path.name


def _plan(tmp_path, folders, per_folder):
    """A plan of real PNG files, `per_folder` in each of the folders, converted to jpg."""
    inputs = []
    for folder in folders:
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
        for i in range(per_folder):
            path = tmp_path / folder / f"{chr(ord('a') + i)}.png"
            Image.new("RGB", (4, 4)).save(path)
            inputs.append(BatchInput(path, None))
    return plan_batch(inputs, "jpg", {})


def _event(index, status, message=None, code=None):
    return ItemFinished(
        index=index,
        status=status,
        output=None,
        code=code,
        message=message,
        input_size=None,
        output_size=None,
        seconds=None,
    )


def _events(spec):
    """Events for a list of statuses; a failed or skipped one carries a message."""
    return [
        _event(i, status, None if status == "converted" else message)
        for i, (status, message) in enumerate(spec)
    ]


def test_batch_all_converted(tmp_path):
    plan = _plan(tmp_path, ["Downloads"], 10)
    events = _events([("converted", None)] * 10)
    assert notices.batch(events, plan) == Notice("10 files converted to JPEG", "Downloads")


def test_batch_one_converted_and_skipped(tmp_path):
    plan = _plan(tmp_path, ["Downloads"], 3)
    events = _events([("converted", None), ("skipped", "x"), ("skipped", "y")])
    assert notices.batch(events, plan) == Notice("1 file converted to JPEG", "Downloads, 2 skipped")


def test_batch_from_several_folders(tmp_path):
    plan = _plan(tmp_path, ["one", "two"], 1)
    events = _events([("converted", None)] * 2)
    assert notices.batch(events, plan).body == "in several folders"


def test_batch_some_failed(tmp_path):
    plan = _plan(tmp_path, ["Downloads"], 10)
    spec = [("failed", "bad data")] * 2 + [("converted", None)] * 8
    assert notices.batch(_events(spec), plan) == Notice(
        "8 of 10 files converted to JPEG", "a.png: bad data, and 1 more", error=True
    )


def test_batch_all_failed(tmp_path):
    plan = _plan(tmp_path, ["Downloads"], 10)
    events = _events([("failed", "bad data")] * 10)
    assert notices.batch(events, plan) == Notice(
        "Could not convert 10 files", "a.png: bad data, and 9 more", error=True
    )


def test_batch_one_failed_is_named(tmp_path):
    plan = _plan(tmp_path, ["Downloads"], 1)
    assert notices.batch(_events([("failed", "bad data")]), plan) == Notice(
        "Could not convert a.png", "a.png: bad data", error=True
    )


def test_batch_all_skipped(tmp_path):
    plan = _plan(tmp_path, ["Downloads"], 3)
    events = _events([("skipped", "already png")] * 3)
    assert notices.batch(events, plan) == Notice("Nothing converted", "a.png: already png")


def test_batch_text_uses_the_file_name_only(tmp_path):
    plan = _plan(tmp_path, ["Downloads"], 1)
    body = notices.batch(_events([("failed", "bad data")]), plan).body
    assert str(tmp_path) not in body


# The flag: `notify.show` is replaced by a list's `append`, so nothing is ever shown.


@pytest.fixture
def shown(monkeypatch):
    notes = []
    monkeypatch.setattr(notify, "show", lambda notice: notes.append(notice) or True)
    return notes


@pytest.fixture(autouse=True)
def started(monkeypatch):
    """The start notices, instead of starting their notifier."""
    notes = []
    monkeypatch.setattr(notify, "start", notes.append)
    return notes


def _pngs(folder, count):
    folder.mkdir(parents=True, exist_ok=True)
    paths = [folder / f"img_{i}.png" for i in range(count)]
    for path in paths:
        Image.new("RGB", (8, 8), "red").save(path)
    return paths


def test_one_file_gives_one_notice(png, shown):
    r = run(png, "-t", "jpg", "--notify")
    assert r.exit_code == 0, r.output
    assert shown == [Notice("Converted to JPEG", "photo.jpg")]


def test_one_file_with_an_alias_target(png, shown):
    run(png, "-t", "jpeg", "--notify")
    assert shown == [Notice("Converted to JPEG", "photo.jpg")]


def test_without_the_flag_nothing_is_shown(png, shown):
    assert run(png, "-t", "jpg").exit_code == 0
    assert shown == []


def test_a_batch_gives_one_notice(tmp_path, shown):
    _pngs(tmp_path, 3)
    r = run(tmp_path / "*.png", "-t", "jpg", "-j", "1", "--notify")
    assert r.exit_code == 0, r.output
    assert shown == [Notice("3 files converted to JPEG", tmp_path.name)]


@pytest.mark.parametrize("out", [False, True], ids=["next to it", "with -o"])
def test_an_existing_output_is_named_without_its_folder(png, tmp_path, shown, out):
    folder = tmp_path / "out" if out else tmp_path
    folder.mkdir(exist_ok=True)
    (folder / "photo.jpg").write_bytes(b"old")
    r = run(png, "-t", "jpg", "--notify", *(["-o", folder] if out else []))
    assert r.exit_code == 3
    assert f"{folder / 'photo.jpg'} already exists" in r.stderr  # the terminal keeps the path
    assert shown == [Notice("Could not convert photo.png", "photo.jpg already exists", error=True)]


@pytest.mark.parametrize("out", [False, True], ids=["next to it", "with -o"])
def test_an_existing_output_in_a_batch_is_named_without_its_folder(tmp_path, shown, out):
    files = _pngs(tmp_path / "pics" / "trip", 2)
    folder = tmp_path / "out" if out else tmp_path / "pics"
    (folder / "trip").mkdir(parents=True, exist_ok=True)
    (folder / "trip" / "img_1.jpg").write_bytes(b"old")
    inputs = [tmp_path / "pics", "-r", "-o", folder] if out else files
    r = run(*inputs, "-t", "jpg", "-j", "1", "--notify", "--json")
    assert r.exit_code == 4
    assert str(folder / "trip" / "img_1.jpg") in str(json.loads(r.stdout)).replace("\\\\", "\\")
    assert shown == [
        Notice("1 of 2 files converted to JPEG", "img_1.png: img_1.jpg already exists", error=True)
    ]


def test_a_missing_file_and_its_suggestion_are_named_without_their_folder(tmp_path, shown):
    _pngs(tmp_path, 1)
    run(tmp_path / "img_9.png", "-t", "jpg", "--notify")
    assert [n.body for n in shown] == ["img_9.png not found. Did you mean: img_0.png?"]


def test_a_missing_file_typed_with_a_relative_path(tmp_path, shown, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _pngs(tmp_path / "pics", 1)
    r = run("./pics/img_9.png", "-t", "jpg", "--notify")
    assert "./pics/img_9.png not found" in r.stderr
    assert [n.body for n in shown] == ["img_9.png not found. Did you mean: img_0.png?"]


def test_a_missing_file_gives_one_notice_naming_it(tmp_path, shown):
    r = run(tmp_path / "gone.png", "-t", "jpg", "--notify")
    assert r.exit_code != 0
    assert len(shown) == 1
    assert shown[0].title == "Could not convert gone.png"
    assert shown[0].error


def test_a_failure_in_a_batch_before_work_names_the_count(tmp_path, shown):
    a, b = _pngs(tmp_path, 2)
    r = run(a, b, "--notify")  # no target, no terminal
    assert r.exit_code == 2
    assert [n.title for n in shown] == ["Could not convert 2 files"]


def test_skip_existing_gives_one_notice(png, shown):
    png.with_suffix(".jpg").write_bytes(b"old")
    r = run(png, "-t", "jpg", "--skip-existing", "--notify")
    assert r.exit_code == 0, r.output
    assert shown == [Notice("Nothing converted", "photo.png: photo.jpg exists")]


def test_update_gives_one_notice(png, shown):
    png.with_suffix(".jpg").write_bytes(b"old")
    run(png, "-t", "jpg", "--update", "--notify")
    assert shown == [Notice("Nothing converted", "photo.png: photo.jpg is up to date")]


def test_a_failed_conversion_gives_one_notice(tmp_path, shown):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    r = run(bad, "-t", "jpg", "--notify")
    assert r.exit_code != 0
    assert len(shown) == 1
    assert shown[0].error


def test_dry_run_gives_none(png, shown):
    assert run(png, "-t", "jpg", "--dry-run", "--notify").exit_code == 0
    assert shown == []


def test_dry_run_failure_gives_none(tmp_path, shown):
    assert run(tmp_path / "gone.png", "-t", "jpg", "--dry-run", "--notify").exit_code != 0
    assert shown == []


def test_dry_run_of_a_batch_gives_none(tmp_path, shown):
    _pngs(tmp_path, 2)
    assert run(tmp_path / "*.png", "-t", "jpg", "--dry-run", "--notify").exit_code == 0
    assert shown == []


def test_ctrl_c_gives_none(tmp_path, monkeypatch, shown):
    _pngs(tmp_path, 2)
    monkeypatch.setattr(runner_mod, "convert", Mock(side_effect=KeyboardInterrupt))
    assert run_main(tmp_path / "*.png", "-t", "jpg", "-j", "1", "--notify").exit_code == 130
    assert shown == []


def test_ctrl_c_with_json_gives_none(tmp_path, monkeypatch, shown):
    _pngs(tmp_path, 2)
    monkeypatch.setattr(runner_mod, "convert", Mock(side_effect=KeyboardInterrupt))
    r = run_main(tmp_path / "*.png", "-t", "jpg", "-j", "1", "--json", "--notify")
    assert r.exit_code == 130
    assert shown == []


def test_json_output_is_the_same_with_the_flag(tmp_path, shown):
    plain = _pngs(tmp_path / "a", 1)[0]
    flagged = _pngs(tmp_path / "b", 1)[0]
    without = json.loads(run(plain, "-t", "jpg", "--json").stdout)
    with_flag = json.loads(run(flagged, "-t", "jpg", "--json", "--notify").stdout)
    assert len(shown) == 1
    assert Path(with_flag.pop("output")).name == Path(without.pop("output")).name
    without.pop("seconds", None)
    with_flag.pop("seconds", None)
    assert with_flag == without


def test_a_notification_that_fails_leaves_the_exit_code(png, monkeypatch):
    monkeypatch.setattr(notify, "show", lambda _notice: False)
    assert run(png, "-t", "jpg", "--notify").exit_code == 0


def test_a_failed_error_notification_leaves_the_exit_status(tmp_path, monkeypatch):
    monkeypatch.setattr(notify, "show", lambda _notice: False)
    plain = run(tmp_path / "gone.png", "-t", "jpg")
    flagged = run(tmp_path / "gone.png", "-t", "jpg", "--notify")
    assert flagged.exit_code == plain.exit_code != 0


# The start notice: sent once the run knows what it converts, before the first conversion.


def test_one_file_says_when_it_starts(png, shown, started):
    assert run(png, "-t", "jpg", "--notify").exit_code == 0
    assert started == [Notice("Converting photo.png to JPEG", png.parent.name)]
    assert shown == [Notice("Converted to JPEG", "photo.jpg")]


def test_the_start_names_the_output_folder(png, tmp_path, started):
    run(png, "-t", "jpg", "--notify", "-o", tmp_path / "out")
    assert [n.body for n in started] == ["out"]


def test_a_batch_says_how_many_files_it_starts(tmp_path, shown, started):
    _pngs(tmp_path, 3)
    assert run(tmp_path / "*.png", "-t", "jpg", "-j", "1", "--notify").exit_code == 0
    assert started == [Notice("Converting 3 files to JPEG", tmp_path.name)]
    assert len(shown) == 1


def test_a_batch_in_several_folders_says_so(tmp_path, started):
    a = _pngs(tmp_path / "a", 1)[0]
    b = _pngs(tmp_path / "b", 1)[0]
    run(a, b, "-t", "jpg", "-j", "1", "--notify")
    assert started == [Notice("Converting 2 files to JPEG", "in several folders")]


def test_a_batch_counts_only_what_it_will_convert(tmp_path, started):
    files = _pngs(tmp_path, 2)
    files[1].with_suffix(".jpg").write_bytes(b"old")
    run(*files, "-t", "jpg", "-j", "1", "--skip-existing", "--notify")
    assert started == [Notice("Converting img_0.png to JPEG", tmp_path.name)]


def test_start_and_end_share_a_tag_and_two_runs_do_not(tmp_path, shown, started):
    first = _pngs(tmp_path / "a", 1)[0]
    second = _pngs(tmp_path / "b", 2)
    run(first, "-t", "jpg", "--notify")
    run(*second, "-t", "jpg", "-j", "1", "--notify")
    assert len(started) == len(shown) == 2
    assert all(started[i].tag and started[i].tag == shown[i].tag for i in range(2))
    assert started[0].tag != started[1].tag


def test_a_failure_after_the_start_replaces_it(png, monkeypatch, shown, started):
    import convertly_cli.convert.command as command

    monkeypatch.setattr(command, "core_convert", _boom)
    run_main(png, "-t", "jpg", "--notify")
    assert [n.title for n in started] == ["Converting photo.png to JPEG"]
    assert len(shown) == 1
    assert shown[0].error
    assert shown[0].tag == started[0].tag


@pytest.mark.parametrize(
    "args",
    [
        ("gone.png", "-t", "jpg", "--notify"),
        ("*.png", "--notify"),  # a batch with no target
        ("img_0.png", "-t", "jpg", "--skip-existing", "--notify"),
        ("*.png", "-t", "jpg", "--skip-existing", "--notify"),
        ("img_0.png", "-t", "jpg", "--dry-run", "--notify"),
        ("*.png", "-t", "jpg", "--dry-run", "--notify"),
        ("img_0.png", "-t", "jpg"),
        ("*.png", "-t", "jpg"),
    ],
    ids=[
        "missing file",
        "no target",
        "nothing to convert",
        "nothing to convert in a batch",
        "dry run",
        "dry run of a batch",
        "without the flag",
        "batch without the flag",
    ],
)
def test_no_start_notice(tmp_path, started, args):
    for path in _pngs(tmp_path, 2):
        path.with_suffix(".jpg").write_bytes(b"old")
    run(*(tmp_path / a if a.endswith(".png") else a for a in args), "-j", "1")
    assert started == []


# Unexpected errors: `convert` ends them itself, so the one notice is sent.


def _boom(*_args, **_kwargs):
    raise RuntimeError("boom")


def _compare(monkeypatch, shown, first, second, patch_target, patch_name):
    """Run `first` args without and `second` with --notify; the output and exit code must match."""
    monkeypatch.setattr(patch_target, patch_name, _boom)
    plain = run_main(*first)
    assert shown == []
    flagged = run_main(*second)
    return plain, flagged


def test_an_unexpected_error_in_one_file_gives_one_notice(png, monkeypatch, shown):
    import convertly_cli.convert.command as command

    plain, flagged = _compare(
        monkeypatch,
        shown,
        (png, "-t", "jpg"),
        (png, "-t", "jpg", "--notify"),
        command,
        "core_convert",
    )
    assert plain.exit_code == flagged.exit_code != 0
    assert "unexpected error: boom" in plain.stderr
    assert (flagged.stdout, flagged.stderr) == (plain.stdout, plain.stderr)
    assert shown == [Notice("Could not convert photo.png", "unexpected error: boom", error=True)]


def test_an_unexpected_error_in_a_batch_gives_one_notice(tmp_path, monkeypatch, shown):
    import convertly_cli.convert.batch as batch

    args = (*_pngs(tmp_path, 2), "-t", "jpg")
    plain, flagged = _compare(monkeypatch, shown, args, (*args, "--notify"), batch, "plan_batch")
    assert plain.exit_code == flagged.exit_code != 0
    assert (flagged.stdout, flagged.stderr) == (plain.stdout, plain.stderr)
    assert shown == [Notice("Could not convert 2 files", "unexpected error: boom", error=True)]


def test_an_unexpected_error_with_json_prints_the_same_object(png, monkeypatch, shown):
    import convertly_cli.convert.command as command

    plain, flagged = _compare(
        monkeypatch,
        shown,
        (png, "-t", "jpg", "--json"),
        (png, "-t", "jpg", "--json", "--notify"),
        command,
        "core_convert",
    )
    assert flagged.stdout == plain.stdout
    assert len(shown) == 1


def test_a_usage_error_passes_through_without_a_notice(png, shown):
    r = run_main(png, "-t", "jpg", "--notify", "--qualty", "5")
    assert r.exit_code == 2
    assert shown == []


def test_an_unexpected_error_with_dry_run_gives_none(png, monkeypatch, shown):
    import convertly_cli.convert.command as command

    monkeypatch.setattr(command, "plan_conversion", _boom)
    assert run_main(png, "-t", "jpg", "--dry-run", "--notify").exit_code != 0
    assert shown == []
