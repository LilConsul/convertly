"""The cached catalog: where it lives, what it holds, and when it is rewritten."""

import json
import os
import sys
from pathlib import Path

import pytest

from convertly_cli.app import cli
from convertly_cli.completion import cache, catalog
from convertly_core.framework import registry

HOME = Path.home()


def test_cache_path_is_per_environment(monkeypatch, tmp_path):
    env = {"CONVERTLY_CACHE_DIR": str(tmp_path)}
    first = cache.cache_path(env)
    monkeypatch.setattr(sys, "prefix", "/some/other/env")
    assert cache.cache_path(env) != first
    assert first.parent == tmp_path
    assert first.name.startswith(f"completion-{cache.SCHEMA}-")
    assert first.suffix == ".json"


@pytest.mark.parametrize(
    ("env", "platform", "expected"),
    [
        ({"LOCALAPPDATA": str(HOME / "L")}, "win32", HOME / "L" / "convertly"),
        ({}, "darwin", HOME / "Library" / "Caches" / "convertly"),
        ({"XDG_CACHE_HOME": str(HOME / "x")}, "linux", HOME / "x" / "convertly"),
        ({"XDG_CACHE_HOME": "relative"}, "linux", HOME / ".cache" / "convertly"),
        ({}, "linux", HOME / ".cache" / "convertly"),
    ],
)
def test_cache_dir_rules(monkeypatch, env, platform, expected):
    monkeypatch.setattr(Path, "home", lambda: HOME)  # conftest moves it on macOS
    monkeypatch.setattr(sys, "platform", platform)
    assert cache.cache_dir(env) == expected


def test_override_wins(tmp_path):
    assert cache.cache_dir({"CONVERTLY_CACHE_DIR": str(tmp_path), "LOCALAPPDATA": "/L"}) == tmp_path


def test_write_then_read_round_trips():
    data = {"schema": cache.SCHEMA, "version": cache.current_version(), "x": [1, "é"]}
    cache.write(data)
    assert cache.read() == data
    assert b"\r\n" not in cache.cache_path().read_bytes()


@pytest.mark.parametrize(
    "content",
    ["", "{", "[]", '{"schema": 0, "version": "0.1.0"}', '{"schema": 1, "version": "9.9.9"}'],
)
def test_read_rejects_bad_files(content):
    path = cache.cache_path()
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")
    assert cache.read() is None


def test_read_of_a_missing_file_is_none():
    assert cache.read() is None


def test_write_leaves_no_temp_files():
    cache.write({"schema": cache.SCHEMA, "version": cache.current_version()})
    assert [p.name for p in cache.cache_path().parent.iterdir()] == [cache.cache_path().name]


def _options(entry):
    return {flag: o for o in entry for flag in (*o["opts"], *o["secondary"])}


def test_build_lists_commands_and_their_options():
    data = catalog.build(cli)
    assert data["schema"] == cache.SCHEMA
    assert data["version"] == cache.current_version()
    convert = data["commands"]["convert"]
    opts = _options(convert["params"])
    assert opts["-t"]["value"] is True
    assert opts["-t"]["optional"] is True
    assert opts["-t"]["complete"] == "targets"
    assert opts["--overwrite"]["value"] is False
    assert opts["-o"]["complete"] == "dir" or opts["-o"]["complete"] == "file"
    assert opts["--help"]["value"] is False
    assert [p["name"] for p in convert["params"] if p["argument"]] == ["files"]
    formats = _options(data["commands"]["formats"]["params"])
    assert formats["--group"]["complete"] == "categories"
    assert set(data["commands"]["completion"]["subcommands"]) == {"show", "install", "uninstall"}
    assert "--version" in _options(data["group_params"])
    assert {"-h", "--help"} <= set(_options(data["group_params"]))
    assert {"-h", "--help"} <= set(_options(data["commands"]["formats"]["params"]))


def test_build_lists_targets_pairs_and_converter_options():
    data = catalog.build(cli)
    assert data["targets"]["md"] == {"html": "fakedoc", "pdf": "fakedoc"}
    assert data["pairs"]["md"]["pdf"] == "fakedoc"
    assert "html" in data["all_targets"]
    assert "fakedoc" in data["converter_names"]
    image = _options(data["converters"]["image"])
    assert image["--quality"]["value"] is True


def test_build_keeps_unavailable_converters_in_pairs(make_converter):
    from convertly_core.framework.requirements import Module

    registry.register(
        make_converter(
            "ghost", {"md"}, {"txt"}, requires=(Module("no_such_module_xyz", extra="ghost"),)
        )
    )
    data = catalog.build(cli)
    assert data["pairs"]["md"]["txt"] == "ghost"
    assert "txt" not in data["targets"]["md"]


def test_build_is_json():
    json.dumps(catalog.build(cli))


def test_refresh_writes_only_on_change(make_converter):
    assert catalog.refresh(cli) is True
    assert catalog.refresh(cli) is False
    registry.register(make_converter("later", {"txt"}, {"pdf"}))
    assert catalog.refresh(cli) is True
    stored = cache.read()
    assert stored is not None
    assert "later" in stored["converter_names"]


def test_refresh_ignores_an_unwritable_folder(monkeypatch, tmp_path):
    (tmp_path / "f").write_text("x")
    monkeypatch.setenv("CONVERTLY_CACHE_DIR", str(tmp_path / "f"))
    assert catalog.refresh(cli) is False
    assert os.environ["CONVERTLY_CACHE_DIR"].endswith("f")


@pytest.mark.parametrize(
    "command", [["completion", "show", "bash"], ["completion", "install", "--json", "fish"]]
)
def test_completion_commands_write_the_cache(command, tmp_path, monkeypatch):
    """Right after `completion install`, the first Tab must already be fast (spec 5.2)."""
    from cli.tests.conftest import run

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    assert run(*command).exit_code == 0
    assert cache.read() is not None
