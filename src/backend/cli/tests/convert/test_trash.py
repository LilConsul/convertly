import pytest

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
