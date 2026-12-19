import json
import re

import pytest

from cli.tests.conftest import run
from convertly_core.framework import catalog

pytest.importorskip("PIL")


def test_info_shows_format_size_and_can_become(png):
    r = run("info", png, "--no-color")

    assert r.exit_code == 0
    assert "PNG (png), image" in r.stdout
    assert re.search(r"Dimensions +8 x 8", r.stdout)
    can_become = next(line for line in r.stdout.splitlines() if "Can become" in line)
    expected = [t.format for t in catalog.targets_for("png") if t.available and t.format != "png"]
    assert "jpg" in expected
    assert can_become.split(maxsplit=2)[-1] == ", ".join(expected)
    assert all(ord(c) < 128 for c in r.stdout)


def test_info_json(png):
    r = run("info", png, "--json")

    data = json.loads(r.stdout)
    assert data["format"] == "png"
    assert data["category"] == "image"
    assert data["size"] == png.stat().st_size
    assert data["extension_format"] == "png"
    assert data["extension_matches"] is True
    assert data["details"]["Dimensions"] == "8 \u00d7 8"
    assert "jpg" in data["can_become"]


def test_info_warns_when_extension_lies(tmp_path):
    from PIL import Image

    liar = tmp_path / "photo.png"
    Image.new("RGB", (4, 4)).save(liar, format="JPEG")

    r = run("info", liar, "--no-color")
    assert r.exit_code == 0
    assert "JPEG" in r.stdout or "jpg" in r.stdout
    assert "the extension says png, but the content is jpg" in r.stdout

    data = json.loads(run("info", liar, "--json").stdout)
    assert data["format"] == "jpg"
    assert data["extension_format"] == "png"
    assert data["extension_matches"] is False


def test_info_empty_file_exit_3(tmp_path):
    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")

    r = run("info", empty, "--no-color")

    assert r.exit_code == 3
    assert "empty" in r.stdout


def test_info_missing_file_exit_3_and_others_still_shown(png, tmp_path, monkeypatch):
    # A relative path keeps the error on one line: rich wraps long absolute temp paths.
    monkeypatch.chdir(tmp_path)
    r = run("info", "nope.png", png, "--no-color")

    assert r.exit_code == 3
    assert "cannot read nope.png" in r.stdout
    assert "PNG (png)" in r.stdout


def test_info_several_files_json_list(png, tmp_path):
    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")

    r = run("info", png, empty, "--json")

    rows = json.loads(r.stdout)
    assert r.exit_code == 3
    assert [row["file"] for row in rows] == [str(png), str(empty)]
    assert rows[0]["format"] == "png"
    assert rows[1]["error"]["code"] == "invalid_input"


def test_info_error_json_matches_convert(tmp_path):
    r = run("info", tmp_path / "nope.png", "--json")

    assert r.exit_code == 3
    error = json.loads(r.stdout)["error"]
    assert error.keys() == {"code", "message", "errors", "suggestions"}
    assert error["errors"] == []
    assert error["suggestions"] == []


def test_info_error_text_matches_convert(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    r = run("info", "nope.png", "--no-color")

    assert r.stdout.startswith("Error: nope.png: cannot read nope.png")


def test_info_takes_alac_in_an_m4a_as_it_is(tmp_path):
    def box(kind: bytes, content: bytes) -> bytes:
        return (8 + len(content)).to_bytes(4, "big") + kind + content

    tracks = box(b"stsd", b"\x00" * 8 + box(b"alac", b"\x00" * 28))
    for kind in (b"stbl", b"minf", b"mdia", b"trak", b"moov"):
        tracks = box(kind, tracks)
    song = tmp_path / "song.m4a"
    song.write_bytes(box(b"ftyp", b"M4A \x00\x00\x00\x00") + tracks)

    data = json.loads(run("info", song, "--json").stdout)
    assert data["format"] == "alac"
    assert data["extension_matches"] is True
