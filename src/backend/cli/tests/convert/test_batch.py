import json
import os
from unittest.mock import Mock

import pytest
from click.testing import CliRunner

import convertly_cli.convert.runner as runner_mod
from cli.tests.conftest import run, run_main
from convertly_cli.app import cli
from convertly_cli.convert import prompts
from convertly_cli.convert.command import prescan

Image = pytest.importorskip("PIL.Image")  # the batch converts real images


def _pngs(folder, count, *, prefix="img"):
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for i in range(count):
        path = folder / f"{prefix}_{i:03d}.png"
        Image.new("RGB", (8, 8), "red").save(path)
        paths.append(path)
    return paths


def _spy_convert(monkeypatch):
    spy = Mock(wraps=runner_mod.convert)
    monkeypatch.setattr(runner_mod, "convert", spy)
    return spy


def test_acceptance_49_of_50(tmp_path):
    _pngs(tmp_path, 49)
    (tmp_path / "img_999.png").write_bytes(b"not an image at all")
    r = run(tmp_path / "*.png", "-t", "jpg", "--jobs", "1")
    assert r.exit_code == 4, r.output
    assert len(list(tmp_path.glob("*.jpg"))) == 49
    assert not (tmp_path / "img_999.jpg").exists()
    failed = [line for line in r.stdout.splitlines() if line.startswith("failed")]
    assert len(failed) == 1
    assert "img_999.png" in failed[0]
    assert "49 converted, 0 skipped, 1 failed" in r.stdout


def test_rerun_with_skip_existing_does_no_work(tmp_path, monkeypatch):
    _pngs(tmp_path, 3)
    assert run(tmp_path / "*.png", "-t", "jpg", "-j", "1").exit_code == 0
    spy = _spy_convert(monkeypatch)
    r = run(tmp_path / "*.png", "-t", "jpg", "-j", "1", "--skip-existing")
    assert r.exit_code == 0, r.output
    assert not spy.called
    assert "0 converted, 3 skipped, 0 failed" in r.stdout


def test_all_unsupported_exits_2(tmp_path):
    a, b = _pngs(tmp_path, 2)
    r = run(a, b, "-t", "mp3")
    assert r.exit_code == 2, r.output
    assert "png -> mp3 is not supported" in r.stdout


def test_any_converted_with_skips_exits_0(tmp_path):
    a, b = _pngs(tmp_path, 2)
    (tmp_path / "a.mp3").write_bytes(b"ID3" + bytes(64))
    r = run(a, b, tmp_path / "a.mp3", "-t", "jpg", "-j", "1")
    assert r.exit_code == 0, r.output


def test_one_glob_match_gives_batch_json(tmp_path):
    _pngs(tmp_path, 1)
    r = run(tmp_path / "*.png", "-t", "jpg", "--json")
    assert r.exit_code == 0, r.output
    body = json.loads(r.stdout)
    assert body["target"] == "jpg"
    assert [item["status"] for item in body["items"]] == ["converted"]
    assert body["summary"]["converted"] == 1


@pytest.mark.parametrize("target", [["-t", "jpg"], []])
def test_unknown_option_stops_before_work(tmp_path, monkeypatch, target):
    a, b = _pngs(tmp_path, 2)
    spy = _spy_convert(monkeypatch)
    r = run_main(a, b, *target, "--qualty", "80")
    assert r.exit_code == 2
    assert "Did you mean" in r.stderr
    assert "--quality" in r.stderr
    assert "unexpected extra argument" not in r.stderr
    assert not spy.called


def test_open_refused_for_batch(tmp_path, monkeypatch):
    a, b = _pngs(tmp_path, 2)
    spy = _spy_convert(monkeypatch)
    r = run(a, b, "-t", "jpg", "--open")
    assert r.exit_code == 2
    assert "--open works with one file; use --reveal" in r.stderr
    assert not spy.called


def test_reveal_shows_the_first_output(tmp_path, monkeypatch):
    a, b = _pngs(tmp_path, 2)
    launch = Mock()
    monkeypatch.setattr("click.launch", launch)
    r = run(a, b, "-t", "jpg", "-j", "1", "--reveal")
    assert r.exit_code == 0, r.output
    launch.assert_called_once_with(str(a.with_suffix(".jpg")), locate=True)


def test_dry_run_lists_items(tmp_path):
    a, b = _pngs(tmp_path, 2)
    (tmp_path / "c.mp3").write_bytes(b"ID3" + bytes(64))
    r = run(a, b, tmp_path / "c.mp3", "-t", "jpg", "--quality", "80", "--dry-run")
    assert r.exit_code == 0, r.output
    lines = r.stdout.splitlines()
    options = "quality=80, strip_metadata=true"  # options left unset (None) are not shown
    assert f"img_000.png -> img_000.jpg  (image, {options})" in lines
    assert f"img_001.png -> img_001.jpg  (image, {options})" in lines
    assert any(line.startswith("skipped c.mp3") and "mp3 -> jpg" in line for line in lines)
    assert not list(tmp_path.glob("*.jpg"))


def test_dry_run_json(tmp_path):
    a, b = _pngs(tmp_path, 2)
    r = run(a, b, "-t", "jpg", "--quality", "80", "--dry-run", "--json")
    assert r.exit_code == 0, r.output
    body = json.loads(r.stdout)
    assert body["target"] == "jpg"
    first = body["items"][0]
    assert first["source"] == str(a)
    assert first["output"] == str(a.with_suffix(".jpg"))
    assert (first["status"], first["converter"]) == ("planned", "image")
    assert first["options"]["quality"] == 80
    assert (first["code"], first["message"]) == (None, None)
    assert not list(tmp_path.glob("*.jpg"))


def test_bad_name_template_stops_before_work(tmp_path, monkeypatch):
    a, b = _pngs(tmp_path, 2)
    spy = _spy_convert(monkeypatch)
    r = run(a, b, "-t", "jpg", "--name", "{nope}.{ext}")
    assert r.exit_code == 2
    assert "{nope}" in r.stderr
    assert not spy.called


def test_batch_name_template(tmp_path):
    a, b = _pngs(tmp_path, 2)
    r = run(a, b, "-t", "jpg", "-j", "1", "--name", "{n}-{stem}.{ext}")
    assert r.exit_code == 0, r.output
    assert (tmp_path / "1-img_000.jpg").is_file()
    assert (tmp_path / "2-img_001.jpg").is_file()


def test_output_dir_is_not_an_input(tmp_path):
    _pngs(tmp_path / "in", 2)
    out = tmp_path / "in" / "out"
    _pngs(out, 1, prefix="old")
    r = run(tmp_path / "in", "-r", "-t", "jpg", "-j", "1", "-o", out, "--json")
    assert r.exit_code == 0, r.output
    sources = [item["source"] for item in json.loads(r.stdout)["items"]]
    assert len(sources) == 2
    assert not any("old_" in s for s in sources)


def test_folder_without_r_is_a_usage_error(tmp_path):
    r = run(tmp_path, "-t", "jpg")
    assert r.exit_code == 2
    assert "is a folder, not a file" in r.stderr
    assert "add -r to convert the files in it" in r.stderr


def test_glob_without_match_is_a_usage_error(tmp_path):
    r = run(tmp_path / "*.png", "-t", "jpg")
    assert r.exit_code == 2
    assert "no files match" in r.stderr


def test_interrupt_exits_130_after_the_summary(tmp_path, monkeypatch):
    _pngs(tmp_path, 2)
    monkeypatch.setattr(runner_mod, "convert", Mock(side_effect=KeyboardInterrupt))
    r = run_main(tmp_path / "*.png", "-t", "jpg", "-j", "1")
    assert r.exit_code == 130
    assert "Stopped at" in r.stdout
    assert "Interrupted." in r.stderr


def test_interrupt_with_json_prints_one_object(tmp_path, monkeypatch):
    _pngs(tmp_path, 2)
    monkeypatch.setattr(runner_mod, "convert", Mock(side_effect=KeyboardInterrupt))
    r = run_main(tmp_path / "*.png", "-t", "jpg", "-j", "1", "--json")
    assert r.exit_code == 130
    body = json.loads(r.stdout)  # one object: no error object after it
    assert body["summary"]["not_started"] == 2


def test_missing_target_without_a_terminal(tmp_path):
    a, b = _pngs(tmp_path, 2)
    r = run(a, b)
    assert r.exit_code == 2
    assert "--to needs a format" in r.stderr


def test_single_file_skip_existing(png):
    png.with_suffix(".jpg").write_bytes(b"old")
    r = run(png, "-t", "jpg", "--skip-existing")
    assert r.exit_code == 0, r.output
    assert r.stdout.strip() == "skipped photo.png: photo.jpg exists"
    assert png.with_suffix(".jpg").read_bytes() == b"old"


def test_single_file_skip_existing_json(png):
    png.with_suffix(".jpg").write_bytes(b"old")
    r = run(png, "-t", "jpg", "--skip-existing", "--json")
    assert r.exit_code == 0, r.output
    body = json.loads(r.stdout)
    assert body["output"] == str(png.with_suffix(".jpg"))
    assert (body["skipped"], body["reason"]) == (True, "exists")


def test_single_file_update_skips_a_newer_output(png):
    output = png.with_suffix(".jpg")
    output.write_bytes(b"old")
    r = run(png, "-t", "jpg", "--update")
    assert r.exit_code == 0, r.output
    assert r.stdout.strip() == "skipped photo.png: photo.jpg is up to date"


def test_single_file_update_replaces_an_older_output(png):
    output = png.with_suffix(".jpg")
    output.write_bytes(b"old")
    old = png.stat().st_mtime - 100
    os.utime(output, (old, old))
    r = run(png, "-t", "jpg", "--update")
    assert r.exit_code == 0, r.output
    assert output.read_bytes() != b"old"


def test_single_file_name(png):
    r = run(png, "-t", "jpg", "--name", "{stem}-small.{ext}")
    assert r.exit_code == 0, r.output
    assert png.with_name("photo-small.jpg").is_file()


def test_single_file_bad_name(png):
    r = run(png, "-t", "jpg", "--name", "a/{stem}.{ext}")
    assert r.exit_code == 2
    assert "name must be a file name" in r.stderr


def test_picker_counts(monkeypatch, tmp_path):
    import questionary

    a, b = _pngs(tmp_path, 2)
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    captured = {}

    def select(_message, choices, **_kwargs):
        captured["choices"] = choices
        return Mock(ask=lambda: "jpg")

    monkeypatch.setattr(questionary, "select", select)
    r = run(a, b, "-j", "1")
    assert r.exit_code == 0, r.output
    titles = [c.title for c in captured["choices"]]
    assert "jpg: 2 of 2 files" in titles
    assert not any(t.startswith("png") for t in titles)  # the files' own format: all skipped
    assert a.with_suffix(".jpg").is_file()


def test_pick_batch_target_orders_by_count(monkeypatch):
    import questionary

    captured = {}

    def select(_message, choices, **_kwargs):
        captured["choices"] = choices
        return Mock(ask=lambda: "gif")

    monkeypatch.setattr(questionary, "select", select)
    assert prompts.pick_batch_target({"bmp": 1, "gif": 3, "jpg": 3}, 3) == "gif"
    assert [c.title for c in captured["choices"]] == [
        "gif: 3 of 3 files",
        "jpg: 3 of 3 files",
        "bmp: 1 of 3 files",
    ]
    assert [c.value for c in captured["choices"]] == ["gif", "jpg", "bmp"]


@pytest.mark.slow
def test_pool_run(tmp_path):
    _pngs(tmp_path, 4)
    r = run(tmp_path / "*.png", "-t", "jpg", "-j", "2", "--json")
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["summary"]["converted"] == 4


@pytest.mark.parametrize(
    ("args", "several"),
    [
        (["a.png", "b.png", "--qualty", "80"], True),
        (["a.png", "--qualty", "80", "b.png"], True),
        (["a.png", "--bogus", "1"], False),
        (["--qualty", "80", "a.png"], False),
        (["a.png", "--qualty=80", "b.png"], True),
        (["a.png", "b.png"], False),  # no typo at all
    ],
)
def test_prescan_tells_a_batch_with_a_typo(args, several):
    assert prescan(args).several_beside_typos is several


@pytest.mark.parametrize("recursive", [["-r"], []])
def test_typo_with_a_folder_gets_did_you_mean(tmp_path, monkeypatch, recursive):
    folder = tmp_path / "in"
    _pngs(folder, 2)
    spy = _spy_convert(monkeypatch)
    r = run_main(folder, *recursive, "--qualty", "80", "-t", "jpg")
    assert r.exit_code == 2
    assert "Did you mean '--quality'?" in r.stderr
    assert "is a folder" not in r.stderr
    assert not spy.called


def test_typo_with_a_glob_gets_did_you_mean(tmp_path):
    _pngs(tmp_path, 2)
    r = run_main(tmp_path / "*.png", "--qualty", "80")
    assert r.exit_code == 2
    assert "Did you mean '--quality'?" in r.stderr


def test_empty_batch_is_a_usage_error(tmp_path):
    folder = tmp_path / "in"
    _pngs(folder / ".hidden", 1)
    r = run(folder, "-r")
    assert r.exit_code == 2
    assert f"no files to convert in {folder}" in r.stderr
    assert "--to needs a format" not in r.stderr


def test_named_file_under_the_output_dir_is_kept(tmp_path):
    out = tmp_path / "out"
    (kept,) = _pngs(out, 1, prefix="kept")
    a, _ = _pngs(tmp_path, 2)
    r = run(a, kept, tmp_path / "*.png", "-t", "jpg", "-o", out, "--dry-run", "--json")
    assert r.exit_code == 0, r.output
    sources = {item["source"] for item in json.loads(r.stdout)["items"]}
    assert str(kept) in sources
    assert len(sources) == 3


def test_dry_run_shows_outputs_under_the_output_dir(tmp_path):
    _pngs(tmp_path / "in", 1, prefix="x")
    _pngs(tmp_path / "in" / "sub", 1, prefix="x")
    out = tmp_path / "out"
    r = run(tmp_path / "in", "-r", "-t", "jpg", "-o", out, "--dry-run")
    assert r.exit_code == 0, r.output
    lines = [line.split("  (")[0] for line in r.stdout.splitlines()]
    assert lines == ["sub/x_000.png -> sub/x_000.jpg", "x_000.png -> x_000.jpg"]


def test_single_file_skip_line_survives_a_narrow_encoding(tmp_path):
    src = tmp_path / "\u65e5\u672c.png"
    Image.new("RGB", (8, 8), "red").save(src)
    src.with_suffix(".jpg").write_bytes(b"old")
    r = CliRunner(charset="cp1252").invoke(cli, [str(src), "-t", "jpg", "--skip-existing"])
    assert r.exit_code == 0, r.output
    assert r.stdout.strip() == "skipped ??.png: ??.jpg exists"


@pytest.mark.parametrize("flag", ["--overwrite", "--update"])
def test_name_never_replaces_an_input(tmp_path, flag):
    folder = tmp_path / "b"
    folder.mkdir()
    Image.new("RGB", (8, 8), "red").save(folder / "1.png")
    Image.new("RGB", (8, 8), "blue").save(folder / "2.jpg")
    Image.new("RGB", (8, 8), "green").save(folder / "2.png")
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    r = run(*sorted(folder.iterdir()), "-t", "gif", "--name", "{n}.png", flag, "-j", "1")
    assert r.exit_code == 0, r.output
    assert {name: (folder / name).read_bytes() for name in before} == before
    assert sorted(p.name for p in folder.iterdir()) == [
        "1-1.png",
        "1.png",
        "2-1.png",
        "2.jpg",
        "2.png",
        "3.png",
    ]


def test_single_file_name_never_replaces_its_input(png):
    before = png.read_bytes()
    r = run(png, "-t", "gif", "--name", png.name, "--overwrite")
    assert r.exit_code == 0, r.output
    assert png.read_bytes() == before
    assert Image.open(png.with_name(f"{png.stem}-1.png")).format == "GIF"


def test_dry_run_exits_4_when_an_item_fails_at_planning(tmp_path):
    a, _ = _pngs(tmp_path, 2)
    a.write_bytes(b"\x89PNG garbage")
    r = run(tmp_path / "*.png", "-t", "jpg", "--dry-run")
    assert r.exit_code == 4, r.output
    assert not list(tmp_path.glob("*.jpg"))


def test_dry_run_exits_2_when_nothing_can_happen(tmp_path):
    a, b = _pngs(tmp_path, 2)
    r = run(a, b, "-t", "mp3", "--dry-run")
    assert r.exit_code == 2, r.output


def test_replace_single_file_other_format(tmp_path, fake_trash):
    (src,) = _pngs(tmp_path, 1)
    r = run(src, "-t", "jpg", "--replace")
    assert r.exit_code == 0, r.output
    assert src.with_suffix(".jpg").exists()
    assert fake_trash.names() == [src.name]
    assert "1 original moved to trash" in r.stdout


def test_replace_same_format_batch(tmp_path, fake_trash):
    paths = _pngs(tmp_path, 2)
    r = run(tmp_path / "*.png", "-t", "png", "--replace", "-j", "1")
    assert r.exit_code == 0, r.output
    assert "already png" not in r.stdout
    assert fake_trash.names() == sorted(p.name for p in paths)
    assert all(p.exists() for p in paths)
    assert not list(tmp_path.glob(".*.convertly-replace"))


@pytest.mark.parametrize("flag", [("-o", "out"), ("--name", "{stem}-x")])
def test_replace_with_output_dir_or_name_is_usage_error(tmp_path, fake_trash, flag):
    (src,) = _pngs(tmp_path, 1)
    r = run(src, "-t", "jpg", "--replace", *flag)
    assert r.exit_code == 2, r.output
    assert "--replace" in r.output
    assert src.exists()
    assert not src.with_suffix(".jpg").exists()
    assert fake_trash.names() == []


def test_replace_skip_existing_keeps_original(tmp_path, fake_trash):
    (src,) = _pngs(tmp_path, 1)
    src.with_suffix(".jpg").write_bytes(b"older result")
    r = run(src, "-t", "jpg", "--replace", "--skip-existing")
    assert r.exit_code == 0, r.output
    assert src.exists()
    assert fake_trash.names() == []


def test_replace_dry_run_trashes_nothing(tmp_path, fake_trash):
    (src,) = _pngs(tmp_path, 1)
    r = run(src, "-t", "jpg", "--replace", "--dry-run")
    assert r.exit_code == 0, r.output
    assert r.stdout.splitlines()[0].endswith("(original to trash)")
    assert src.exists()
    assert not src.with_suffix(".jpg").exists()
    assert fake_trash.names() == []


def test_replace_dry_run_json_marks_in_place(tmp_path, fake_trash):  # noqa: ARG001 - no real trash
    (src,) = _pngs(tmp_path, 1)
    r = run(src, "-t", "jpg", "--replace", "--dry-run", "--json")
    (item,) = json.loads(r.stdout)["items"]
    assert item["in_place"] is True


def test_replace_json_items_have_trashed(tmp_path, fake_trash):  # noqa: ARG001 - no real trash
    (src,) = _pngs(tmp_path, 1)
    r = run(src, "-t", "jpg", "--replace", "--json")
    assert r.exit_code == 0, r.output
    (item,) = json.loads(r.stdout)["items"]
    assert item["trashed"] is True


def test_replace_trash_failure_exits_4(tmp_path, fake_trash):
    (src,) = _pngs(tmp_path, 1)
    fake_trash.error = OSError("no trash on this drive")
    r = run(src, "-t", "jpg", "--replace")
    assert r.exit_code == 4, r.output
    assert src.exists()
    assert src.with_suffix(".jpg").exists()
    assert "could not move" in r.stdout


def test_staging_file_is_not_an_input(tmp_path):
    _pngs(tmp_path, 1)
    Image.new("RGB", (8, 8)).save(tmp_path / ".img_000.png.convertly-replace", format="PNG")
    r = run(tmp_path, "-r", "-t", "jpg", "--dry-run")
    assert r.exit_code == 0, r.output
    assert "convertly-replace" not in r.stdout
