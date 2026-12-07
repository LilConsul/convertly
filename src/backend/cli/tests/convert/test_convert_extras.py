import json
import os
from pathlib import Path

import click
import pytest

from cli.tests.conftest import run


def test_dry_run_writes_nothing_and_names_real_path(png):
    r = run(png, "-t", "jpg", "--dry-run", "--json")
    planned = Path(json.loads(r.stdout)["output"])
    assert not planned.exists()
    run(png, "-t", "jpg")
    assert planned.exists()


def test_dry_run_fails_like_real_run(png):
    png.with_suffix(".jpg").write_bytes(b"x")
    assert run(png, "-t", "jpg", "--dry-run").exit_code == 3


def test_keep_times(png):
    os.utime(png, (1_000_000_000, 1_000_000_000))
    run(png, "-t", "jpg", "--keep-times")
    assert png.with_suffix(".jpg").stat().st_mtime == 1_000_000_000


@pytest.mark.parametrize(("flag", "locate"), [("--open", False), ("--reveal", True)])
def test_open_and_reveal(png, monkeypatch, flag, locate):
    calls = []
    monkeypatch.setattr(
        click,
        "launch",
        lambda url, wait=False, locate=False: calls.append((url, locate)),  # noqa: ARG005
    )
    run(png, "-t", "jpg", flag)
    assert calls == [(str(png.with_suffix(".jpg")), locate)]
