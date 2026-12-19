"""Tests for formats_docs.py. CI also runs them without the backend, so they never import it."""

import formats_docs
import pytest
from formats_docs import BEGIN, CLI_README, END, REFERENCE, MarkerError, main, replace_block


def test_replace_block_keeps_the_text_around_it_and_is_stable():
    once = replace_block(f"before\n{BEGIN}\nold\n{END}\nafter\n", "new")

    assert once == f"before\n{BEGIN}\n\nnew\n\n{END}\nafter\n"
    assert replace_block(once, "new") == once


@pytest.mark.parametrize("text", ["none", BEGIN, f"{END}{BEGIN}", f"{BEGIN}{END}{BEGIN}{END}"])
def test_replace_block_refuses_broken_markers(text):
    with pytest.raises(MarkerError):
        replace_block(text, "new")


def test_check_names_stale_files_and_writes_nothing(tmp_path, monkeypatch, capsys):
    (tmp_path / CLI_README).parent.mkdir(parents=True)
    (tmp_path / "docs").mkdir()
    (tmp_path / CLI_README).write_text("old", encoding="utf-8")
    monkeypatch.setattr(formats_docs, "render", lambda _root: {REFERENCE: "a\n", CLI_README: "b\n"})

    assert main(["--check"], tmp_path) == 1
    err = capsys.readouterr().err
    assert REFERENCE in err
    assert CLI_README in err
    assert not (tmp_path / REFERENCE).exists()

    assert main([], tmp_path) == 0
    assert (tmp_path / REFERENCE).read_bytes() == b"a\n"
    assert main(["--check"], tmp_path) == 0
