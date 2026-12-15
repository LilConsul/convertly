import json
from pathlib import Path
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


def test_skipped():
    assert notices.skipped("photo.jpg", "photo.png exists") == Notice(
        "Nothing converted", "photo.jpg: photo.png exists"
    )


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
