"""The fast answer must print exactly what the full Click path prints, or step aside."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from cli.tests.completion.conftest import env_for
from convertly_cli.app import cli
from convertly_cli.completion import cache, catalog
from convertly_cli.completion.fast import answer
from convertly_cli.completion.words import SHELLS

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)

CASES = [
    "convertly ",
    "convertly fo",
    "convertly -",
    "convertly --",
    "convertly --he",
    "convertly ph",
    "convertly photo.png ",
    "convertly photo.png -t ",
    "convertly photo.png -t j",
    "convertly photo.png -t J",
    "convertly photo.png --to ",
    "convertly convert photo.png -t ",
    "convertly -t ",
    "convertly -t jpg photo.png -",
    "convertly missing.png -t ",
    "convertly empty.png -t ",
    "convertly notes.md -t ",
    "convertly data.json -t p",
    "convertly 'my photo.png' -t ",
    "convertly photo.png -t jpg --q",
    "convertly photo.png -t jpg -",
    "convertly photo.png -t --q",
    "convertly photo.png -t jpg --",
    "convertly photo.png -t jpg --overwrite -",
    "convertly photo.png -t jpg --quality ",
    "convertly photo.png -o ",
    "convertly photo.png -o out -",
    "convertly photo.png --log-file ",
    "convertly photo.png --to=jpg -",
    "convertly formats ",
    "convertly formats im",
    "convertly formats -",
    "convertly formats --from ",
    "convertly formats --to j",
    "convertly formats --group ",
    "convertly formats --converter ",
    "convertly formats --json --",
    "convertly completion ",
    "convertly completion s",
    "convertly completion -",
    "convertly completion show ",
    "convertly completion install p",
    "convertly completion install --",
    "convertly version ",
    "convertly version -",
    # A value option typed last has no value yet: Click does not count it as given.
    "convertly photo.png -o --",
    "convertly photo.png -t jpg --quality --",
    "convertly formats --from --",
    "convertly --log-file -",
    # A bare "-" is a value, not an option: `-t -` takes it as the target.
    "convertly -t - ",
    "convertly --to - c",
    # FILE... takes more words: Tab keeps offering paths, and a batch offers no converter options.
    "convertly photo.png no",
    "convertly photo.png notes.md ",
    "convertly photo.png notes.md -t jpg --q",
    "convertly photo.png -r -t jpg --q",
    "convertly photo.png notes.md -t ",
]

# Cases the fast path hands to Click: it must answer None, never a different text.
FALLBACK_CASES = [
    "convertly -- photo.png -t ",  # end of options
    "convertly photo.png -t jpg --resize 800, ",  # a dimension value the shell split
    "convertly photo.png -tjpg -",  # a short option with its value attached
    "convertly --version ",  # a group option before the command
    "convertly photo.png --to=",  # an option and its value in the word being completed
    "convertly completion nope ",  # an unknown subcommand
    "convertly photo.png --no-such-flag ",  # an option Click does not know
]


@pytest.fixture
def files(tmp_path, monkeypatch):
    """The files the cases name, in the current folder, and a fresh catalog."""
    (tmp_path / "photo.png").write_bytes(PNG)
    (tmp_path / "my photo.png").write_bytes(PNG)
    (tmp_path / "empty.png").write_bytes(b"")
    (tmp_path / "notes.md").write_text("# hi\n", encoding="utf-8")
    (tmp_path / "data.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    cache.write(catalog.build(cli))
    return tmp_path


def _env(shell, line):
    return {**os.environ, **env_for(shell, line)}


def full_output(shell, line):
    env = {"_CONVERTLY_COMPLETE": f"{shell}_complete", **env_for(shell, line)}
    return CliRunner().invoke(cli, [], prog_name="convertly", env=env).stdout


@pytest.mark.usefixtures("files")
@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("line", CASES)
def test_fast_matches_full_path(line, shell):
    fast = answer(f"{shell}_complete", _env(shell, line))
    assert fast is not None, "the fast path should answer this case"
    assert fast == full_output(shell, line)


@pytest.mark.usefixtures("files")
@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("line", FALLBACK_CASES)
def test_fast_falls_back(line, shell):
    assert answer(f"{shell}_complete", _env(shell, line)) is None


@pytest.mark.usefixtures("files")
def test_source_instruction_falls_back():
    assert answer("bash_source", _env("bash", "convertly ")) is None


@pytest.mark.usefixtures("files")
def test_unknown_shell_falls_back():
    assert answer("tcsh_complete", _env("bash", "convertly ")) is None


def test_missing_cache_falls_back():
    assert answer("bash_complete", _env("bash", "convertly ")) is None


@pytest.mark.usefixtures("files")
def test_stale_cache_falls_back():
    data = catalog.build(cli)
    data["version"] = "0.0.0"
    path = cache.cache_path()
    path.write_text(json.dumps(data), encoding="utf-8")
    assert answer("bash_complete", _env("bash", "convertly ")) is None


@pytest.mark.usefixtures("files")
def test_any_error_falls_back(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError

    monkeypatch.setattr(cache, "read", boom)
    assert answer("bash_complete", _env("bash", "convertly ")) is None


def test_fast_module_imports_nothing_heavy():
    code = (
        "import sys, convertly_cli.completion.fast; "
        "print(sorted(m for m in sys.modules if m.split('.')[0] in "
        "{'click', 'rich', 'rich_click', 'pydantic', 'questionary'} "
        "or m.startswith(('convertly_core.framework', 'convertly_core.engine'))))"
    )
    run = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=Path.cwd()
    )
    assert run.stdout.strip() == "[]"


def test_default_command_matches_the_app():
    """fast.py cannot import the app, so it repeats `DefaultGroup.default_command`."""
    from convertly_cli.app import cli
    from convertly_cli.completion import fast

    assert cli.default_command == fast.DEFAULT_COMMAND


@pytest.mark.usefixtures("files")
@pytest.mark.parametrize("shell", SHELLS)
def test_tab_after_second_file_completes_paths(shell):
    line = "convertly photo.png notes.md "
    fast = answer(f"{shell}_complete", _env(shell, line))
    assert fast is not None, "the fast path should answer this case"
    assert fast == full_output(shell, line)
    assert fast == answer(f"{shell}_complete", _env(shell, "convertly photo.png "))
