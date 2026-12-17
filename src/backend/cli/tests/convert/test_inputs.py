from pathlib import Path

import pytest

from convertly_cli.convert.inputs import InputsError, expand, is_batch


def touch(base: Path, *names: str) -> None:
    for name in names:
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")


def test_is_batch_rules(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    touch(tmp_path, "a.png", "b.png")
    (tmp_path / "dir").mkdir()
    assert not is_batch(["a.png"], recursive=False)
    assert is_batch(["a.png", "b.png"], recursive=False)
    assert is_batch(["*.png"], recursive=False)
    assert is_batch(["dir"], recursive=False)
    assert is_batch(["a.png"], recursive=True)


def test_glob_expands_on_any_os(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    touch(tmp_path, "b.png", "a.png", "c.jpg")
    result = expand(["*.png"], recursive=False, exclude=None)
    assert [(item.src, item.relative) for item in result] == [
        (Path("a.png"), None),
        (Path("b.png"), None),
    ]


def test_recursive_glob_keeps_structure(tmp_path):
    touch(tmp_path, "shots/x/y.png", "shots/top.png")
    result = expand([f"{tmp_path.as_posix()}/shots/**/*.png"], recursive=False, exclude=None)
    by_name = {item.src.name: item.relative for item in result}
    assert by_name == {"y.png": Path("x"), "top.png": None}


def test_folder_contents_keep_structure(tmp_path):
    touch(tmp_path, "photos/old/a.png", "photos/b.png")
    result = expand([str(tmp_path / "photos")], recursive=True, exclude=None)
    by_name = {item.src.name: item.relative for item in result}
    assert by_name == {"a.png": Path("old"), "b.png": None}


def test_hidden_files_left_out(tmp_path):
    touch(tmp_path, "photos/.hidden.png", "photos/.git/x.png", "photos/a.png")
    folder = expand([str(tmp_path / "photos")], recursive=True, exclude=None)
    globbed = expand([f"{tmp_path.as_posix()}/photos/**/*.png"], recursive=False, exclude=None)
    assert [item.src.name for item in folder] == ["a.png"]
    assert [item.src.name for item in globbed] == ["a.png"]


def test_folder_without_r_errors_with_hint(tmp_path):
    with pytest.raises(InputsError) as caught:
        expand([str(tmp_path)], recursive=False, exclude=None)
    assert caught.value.message == f"{tmp_path} is a folder, not a file"
    assert caught.value.hint == "add -r to convert the files in it"


def test_glob_without_match_errors(tmp_path):
    pattern = f"{tmp_path.as_posix()}/*.png"
    with pytest.raises(InputsError) as caught:
        expand([pattern], recursive=False, exclude=None)
    assert caught.value.message == f"no files match {pattern}"
    assert caught.value.hint is None


def test_literal_name_with_brackets_wins(tmp_path):
    touch(tmp_path, "photo[1].png", "photo1.png")
    name = str(tmp_path / "photo[1].png")
    assert not is_batch([name], recursive=False)
    assert [item.src for item in expand([name], recursive=False, exclude=None)] == [Path(name)]


def test_output_dir_excluded(tmp_path):
    touch(tmp_path, "photos/a.png", "photos/out/a.png")
    out = tmp_path / "photos" / "out"
    result = expand([f"{tmp_path.as_posix()}/photos/**/*.png"], recursive=False, exclude=out)
    assert [item.src.name for item in result] == ["a.png"]
    assert out not in result[0].src.parents


def test_named_file_under_output_dir_kept(tmp_path):
    touch(tmp_path, "photos/a.png", "photos/out/a.png")
    out = tmp_path / "photos" / "out"
    named = str(out / "a.png")
    result = expand([named, str(tmp_path / "photos")], recursive=True, exclude=out)
    assert sorted(item.src for item in result) == sorted([out / "a.png", tmp_path / "photos/a.png"])


def test_duplicates_removed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    touch(tmp_path, "a.png", "b.png")
    result = expand(["a.png", "*.png"], recursive=False, exclude=None)
    assert [item.src for item in result] == [Path("a.png"), Path("b.png")]


def test_literal_names_are_never_patterns(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    touch(tmp_path, "a1.png")
    assert is_batch(["a[1].png"], recursive=False)
    assert not is_batch(["a[1].png"], recursive=False, literal=True)
    result = expand(["a[1].png"], recursive=False, exclude=None, literal=True)
    assert [item.src for item in result] == [Path("a[1].png")]
