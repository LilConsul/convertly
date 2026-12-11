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


def test_stray_word_after_a_file_is_a_second_input(png, monkeypatch):
    """With FILE... a word after the file is another input; a missing one fails on its own."""
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    monkeypatch.setattr(prompts, "pick_batch_target", Mock(return_value="jpg"))
    single = Mock()
    monkeypatch.setattr(prompts, "pick_target", single)
    r = run(png, "--resize", "8", "extra", "-j", "1")
    assert r.exit_code == 4, r.output
    assert any(line.startswith("failed extra") for line in r.stdout.splitlines())
    assert png.with_suffix(".jpg").is_file()
    assert not single.called
