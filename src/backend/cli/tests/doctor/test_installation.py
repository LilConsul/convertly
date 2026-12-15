import json
from importlib import metadata

import pytest

from convertly_cli.completion.install import MARKER
from convertly_cli.doctor import installation
from convertly_cli.doctor.installation import Package


class FakeDist:
    def __init__(self, direct_url):
        self.direct_url = direct_url

    def read_text(self, name):
        return self.direct_url if name == "direct_url.json" else None


def test_install_detects_editable(monkeypatch):
    url = json.dumps({"url": "file:///D:/code/convertly", "dir_info": {"editable": True}})
    monkeypatch.setattr(metadata, "distribution", lambda _: FakeDist(url))
    source = installation.install().editable_source
    assert source is not None
    assert source.replace("\\", "/").endswith("D:/code/convertly")


def test_install_not_editable(monkeypatch):
    url = json.dumps({"url": "file:///x", "dir_info": {}})
    monkeypatch.setattr(metadata, "distribution", lambda _: FakeDist(url))
    assert installation.install().editable_source is None
    monkeypatch.setattr(metadata, "distribution", lambda _: FakeDist(None))
    assert installation.install().editable_source is None


def test_packages_lists_both_distributions_and_skips_the_core_itself():
    found = {p.name: p for p in installation.packages()}
    assert found["click"].required_by == "convertly-cli"
    assert found["click"].wanted.startswith("==")
    assert found["pydantic"].required_by == "convertly-core"
    assert found["pillow"].optional_extra == "image"
    assert "convertly-core" not in found


def test_packages_flags_missing_and_mismatch(monkeypatch):
    real = metadata.version

    def fake(name):
        if name == "questionary":
            raise metadata.PackageNotFoundError(name)
        if name == "rich":
            return "0.0.1"
        return real(name)

    monkeypatch.setattr(metadata, "version", fake)
    found = {p.name: p for p in installation.packages()}
    assert found["questionary"].problem == "missing"
    assert found["questionary"].installed is None
    assert found["rich"].problem == "mismatch"
    assert found["rich"].installed == "0.0.1"
    assert found["click"].problem is None


def test_optional_extra_missing_is_not_a_problem_for_strict():
    optional = Package("numpy", "==2.5.5", None, "convertly-core", "image")
    required = Package("click", "==8.5.1", None, "convertly-cli", None)
    assert optional.problem == "missing"
    assert not optional.blocking
    assert required.blocking
    assert Package("numpy", "==2.5.5", "1.0", "convertly-core", "image").blocking


def test_unpinned_specifier_is_never_a_mismatch():
    assert Package("send2trash", ">=2.2.0", "1.0", "convertly-cli", None).problem is None


@pytest.fixture
def shell_files(tmp_path, monkeypatch):
    monkeypatch.setattr(installation, "script_path", lambda shell: tmp_path / f"script.{shell}")
    rc = tmp_path / "rc"
    monkeypatch.setattr(installation, "hook_files", lambda shell: [] if shell == "fish" else [rc])
    return tmp_path, rc


def test_completions_reports_installed_shell(shell_files):
    tmp_path, rc = shell_files
    (tmp_path / "script.bash").write_text("x", encoding="utf-8")
    rc.write_text(f"{MARKER}\nsource it\n", encoding="utf-8")
    shells, cache, cache_exists = installation.completions()
    bash = next(c for c in shells if c.shell == "bash")
    assert bash.installed
    assert bash.script_exists
    assert bash.hook_file == str(rc)
    assert cache.endswith(".json")
    assert not cache_exists


@pytest.mark.usefixtures("shell_files")
def test_completions_not_installed():
    shells, _, _ = installation.completions()
    zsh = next(c for c in shells if c.shell == "zsh")
    assert not zsh.installed
    assert not zsh.script_exists
    assert zsh.hook_file is None


def test_completions_script_without_hook_is_not_installed(shell_files):
    tmp_path, _ = shell_files
    (tmp_path / "script.zsh").write_text("x", encoding="utf-8")
    (tmp_path / "script.fish").write_text("x", encoding="utf-8")
    shells, _, _ = installation.completions()
    by_shell = {c.shell: c for c in shells}
    assert not by_shell["zsh"].installed
    assert by_shell["fish"].installed  # fish needs no hook line
