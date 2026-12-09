import json
from unittest.mock import Mock

import pytest

from cli.tests.conftest import run
from convertly_cli.convert import prompts


def _planned_resize(*args):
    r = run(*args, "--dry-run", "--json")
    assert r.exit_code == 0, r.output
    return json.loads(r.stdout)["options"]["resize"]


@pytest.mark.parametrize(
    "words",
    [
        ["800,", "100"],
        ["800", "100"],
        ["800", ",", "100"],
        ["800", "x", "100"],
        ["800x", "100"],
        ["800", ",100"],
        ["800*", "100"],
    ],
)
def test_dimensions_split_by_the_shell_are_joined(png, words):
    assert _planned_resize(png, "-t", "png", "--resize", *words) == "800x100"


def test_attached_dimensions_split_by_the_shell_are_joined(png):
    assert _planned_resize(png, "-t", "png", "--resize=800,", "100") == "800x100"


def test_one_number_is_not_joined_with_the_file(png):
    assert _planned_resize("--resize", "4", png, "-t", "png") == "4x4"


def test_stray_argument_is_reported_before_the_picker(png, monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    picker = Mock()
    monkeypatch.setattr(prompts, "pick_target", picker)
    r = run(png, "--resize", "8", "extra")
    assert r.exit_code == 2
    assert "extra" in r.stderr
    assert not picker.called
