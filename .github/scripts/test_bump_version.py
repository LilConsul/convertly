"""Tests for bump_version.py."""

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from bump_version import BumpError, bump, current, main

ROOT = Path(__file__).parents[2]
FILES = (
    "src/backend/core/pyproject.toml",
    "src/backend/cli/pyproject.toml",
    "src/backend/core/convertly_core/__init__.py",
)


@pytest.fixture
def repo(tmp_path):
    """The three real files, so a change in their shape fails here."""
    for name in FILES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    return tmp_path


def snapshot(root):
    return {name: (root / name).read_bytes() for name in FILES}


def test_bump_changes_all_four_places(repo):
    bump(repo, "9.8.7")
    core = (repo / "src/backend/core/pyproject.toml").read_text("utf-8")
    cli = (repo / "src/backend/cli/pyproject.toml").read_text("utf-8")
    init = (repo / "src/backend/core/convertly_core/__init__.py").read_text("utf-8")
    assert 'version = "9.8.7"' in core
    assert 'version = "9.8.7"' in cli
    assert '"convertly-core[all]==9.8.7"' in cli
    assert '__version__ = "9.8.7"' in init
    assert current(repo) == "9.8.7"


def test_bump_keeps_lf_line_endings(repo):
    bump(repo, "9.8.7")
    assert all(b"\r" not in data for data in snapshot(repo).values())


@pytest.mark.parametrize("version", ["v0.3.0", "0.3", "0.3.0rc1", "", "0.3.0 "])
def test_bump_refuses_other_versions(repo, version):
    before = snapshot(repo)
    with pytest.raises(BumpError, match=r"X\.Y\.Z"):
        bump(repo, version)
    assert snapshot(repo) == before


def test_bump_writes_nothing_when_a_file_changed_shape(repo):
    cli = repo / "src/backend/cli/pyproject.toml"
    cli.write_text(cli.read_text("utf-8").replace("convertly-core[all]==", "other=="), "utf-8")
    before = snapshot(repo)
    with pytest.raises(BumpError, match="cli/pyproject.toml"):
        bump(repo, "9.8.7")
    assert snapshot(repo) == before


def test_check_compares_the_tag(repo, capsys):
    bump(repo, "9.8.7")
    assert main(["--check", "v9.8.7"], root=repo) == 0
    assert main(["--check", "v9.8.8"], root=repo) == 1
    assert main(["--check", "9.8.7"], root=repo) == 1
    assert "9.8.7" in capsys.readouterr().err
