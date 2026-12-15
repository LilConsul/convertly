"""Tests for release.py, against a real remote in a temporary folder."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from bump_version import FILES, bump
from release import main

ROOT = Path(__file__).parents[2]


def git(cwd, *args):
    identity = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false")
    done = subprocess.run(
        ["git", *identity, *args], cwd=cwd, check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


@pytest.fixture
def clone(tmp_path, monkeypatch):
    """A clone whose remote has version 9.8.7 on master."""
    # Git sets GIT_DIR and friends inside a hook: they would point at the real repository.
    for name in [n for n in os.environ if n.startswith("GIT_")]:
        monkeypatch.delenv(name)
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    git(tmp_path, "init", "-q", "--bare", "-b", "master", str(remote))
    git(tmp_path, "clone", "-q", str(remote), str(work))
    for name in FILES:
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, work / name)
    bump(work, "9.8.7")
    git(work, "add", ".")
    git(work, "commit", "-q", "-m", "first")
    git(work, "push", "-q", "origin", "HEAD:master")
    return work


def answer(monkeypatch, text):
    monkeypatch.setattr("builtins.input", lambda _prompt: text)


def remote_tags(work):
    return git(work, "ls-remote", "--tags", "origin")


def test_yes_tags_master_on_the_remote(clone, monkeypatch, capsys):
    answer(monkeypatch, "y")
    assert main(root=clone) == 0
    master = git(clone, "rev-parse", "origin/master")
    assert remote_tags(clone).split() == [master, "refs/tags/v9.8.7"]
    assert "v9.8.7" in capsys.readouterr().out


def test_local_work_does_not_change_the_release(clone, monkeypatch):
    """Another branch, a local version bump and an unpushed commit are all ignored."""
    master = git(clone, "rev-parse", "origin/master")
    git(clone, "switch", "-q", "-c", "feature")
    bump(clone, "10.0.0")
    git(clone, "commit", "-q", "-a", "-m", "local")
    answer(monkeypatch, "y")
    assert main(root=clone) == 0
    assert remote_tags(clone).split() == [master, "refs/tags/v9.8.7"]


@pytest.mark.parametrize("text", ["", "n", "no", "yep"])
def test_anything_but_yes_publishes_nothing(clone, monkeypatch, text):
    answer(monkeypatch, text)
    assert main(root=clone) == 1
    assert remote_tags(clone) == ""


def test_no_terminal_publishes_nothing(clone, monkeypatch):
    def closed(_prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", closed)
    assert main(root=clone) == 1
    assert remote_tags(clone) == ""


def test_a_released_version_needs_a_bump(clone, monkeypatch, capsys):
    git(clone, "push", "-q", "origin", "origin/master:refs/tags/v9.8.7")
    before = remote_tags(clone)
    answer(monkeypatch, "y")
    assert main(root=clone) == 1
    assert "make bump" in capsys.readouterr().err
    assert remote_tags(clone) == before


def test_an_unreachable_remote_is_a_short_error(clone, monkeypatch, capsys):
    git(clone, "remote", "set-url", "origin", str(clone / "nowhere"))
    answer(monkeypatch, "y")
    assert main(root=clone) == 1
    assert capsys.readouterr().err.startswith("release: ")
