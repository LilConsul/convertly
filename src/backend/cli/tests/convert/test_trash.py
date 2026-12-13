import pytest

from convertly_cli.convert import trash
from convertly_cli.convert.trash import replace_original, staging_path


def test_staging_path_is_hidden_next_to_the_original(tmp_path):
    assert staging_path(tmp_path / "a.png") == tmp_path / ".a.png.convertly-replace"


def test_replace_original_other_format(tmp_path, fake_trash):
    src, output = tmp_path / "a.png", tmp_path / "a.jpg"
    src.write_bytes(b"old")
    output.write_bytes(b"new")

    assert replace_original(src, output) == output

    assert fake_trash.names() == ["a.png"]
    assert not src.exists()
    assert output.read_bytes() == b"new"


def test_replace_original_same_format(tmp_path, fake_trash):
    src = tmp_path / "a.png"
    src.write_bytes(b"old")
    staging_path(src).write_bytes(b"new")

    assert replace_original(src, staging_path(src)) == src

    assert fake_trash.names() == ["a.png"]
    assert src.read_bytes() == b"new"
    assert not staging_path(src).exists()


@pytest.mark.parametrize("same_format", [False, True])
def test_trash_failure_keeps_both(tmp_path, fake_trash, same_format):
    src = tmp_path / "a.png"
    src.write_bytes(b"old")
    output = staging_path(src) if same_format else tmp_path / "a.jpg"
    output.write_bytes(b"new")
    fake_trash.error = OSError("no trash on this drive")

    with pytest.raises(OSError, match="no trash on this drive"):
        replace_original(src, output)

    assert src.read_bytes() == b"old"
    assert output.read_bytes() == b"new"


def _bin(tmp_path):
    folder = tmp_path / "bin"
    folder.mkdir()
    return folder


def test_checked_recycle_keeps_nothing_behind(tmp_path):
    src = tmp_path / "a.png"
    src.write_bytes(b"old")
    folder = _bin(tmp_path)

    trash.recycle_checked(src, lambda p: p.rename(folder / p.name))

    assert (folder / "a.png").read_bytes() == b"old"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bin"]


def test_checked_recycle_restores_a_file_deleted_for_good(tmp_path):
    src = tmp_path / "a.png"
    src.write_bytes(b"old")

    with pytest.raises(OSError, match="no trash"):
        trash.recycle_checked(src, lambda p: p.unlink())

    assert src.read_bytes() == b"old"
    assert [p.name for p in tmp_path.iterdir()] == ["a.png"]


def test_checked_recycle_passes_on_a_failure(tmp_path):
    src = tmp_path / "a.png"
    src.write_bytes(b"old")

    def refuse(_path):
        raise OSError("access denied")

    with pytest.raises(OSError, match="access denied"):
        trash.recycle_checked(src, refuse)

    assert [p.name for p in tmp_path.iterdir()] == ["a.png"]


def test_checked_recycle_refuses_without_hard_links(tmp_path, monkeypatch):
    src = tmp_path / "a.png"
    src.write_bytes(b"old")
    sent = []

    def no_links(_self, _target):
        raise OSError(1, "links not supported")

    monkeypatch.setattr(type(src), "hardlink_to", no_links)
    with pytest.raises(OSError, match="cannot tell"):
        trash.recycle_checked(src, sent.append)

    assert sent == []
    assert src.read_bytes() == b"old"


@pytest.mark.parametrize("windows", [True, False])
def test_move_to_trash_checks_on_windows(tmp_path, monkeypatch, windows):
    src = tmp_path / "a.png"
    src.write_bytes(b"old")
    monkeypatch.setattr(trash, "CHECK_RECYCLED", windows)
    monkeypatch.setattr(trash, "send2trash", lambda p: p.unlink())

    if windows:
        with pytest.raises(OSError, match="no trash"):
            trash.move_to_trash(src)
        assert src.exists()
    else:
        trash.move_to_trash(src)
        assert not src.exists()


def test_rename_failure_after_trash_says_so(tmp_path, fake_trash, monkeypatch):
    src = tmp_path / "a.png"
    src.write_bytes(b"old")
    staging_path(src).write_bytes(b"new")

    def locked(_self, _target):
        raise PermissionError(13, "file in use")

    monkeypatch.setattr(type(src), "replace", locked)
    with pytest.raises(trash.NotRenamedError):
        replace_original(src, staging_path(src))

    assert fake_trash.names() == ["a.png"]
    assert staging_path(src).read_bytes() == b"new"
