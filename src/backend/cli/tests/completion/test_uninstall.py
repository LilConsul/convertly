"""`convertly completion uninstall`, and leftovers that stay harmless when convertly is gone."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cli.tests.conftest import run
from convertly_cli.completion import cache

MARKER = "# convertly completion"
OTHER = "alias ll='ls -l'\n"


@pytest.fixture
def home(tmp_path, monkeypatch):
    from convertly_cli.completion import install

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(install, "data_dir", lambda: tmp_path / "data")
    profile = tmp_path / "Documents" / "PowerShell" / "profile.ps1"
    monkeypatch.setattr(install, "powershell_profile", lambda: profile)
    monkeypatch.setattr(install, "powershell_profiles", lambda: [profile])
    return tmp_path


def _uninstall(*args):
    result = run("completion", "uninstall", *args, "--json")
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


@pytest.mark.usefixtures("home")
@pytest.mark.parametrize("shell", ["bash", "zsh", "powershell", "fish"])
def test_uninstall_removes_script_and_hook(shell):
    data = json.loads(run("completion", "install", shell, "--json").stdout)
    script = Path(data["script"])
    hook_file = None if data["hook_file"] is None else Path(data["hook_file"])
    if hook_file is not None:
        hook_file.write_text(OTHER + hook_file.read_text(encoding="utf-8-sig"), encoding="utf-8")
    removed = _uninstall(shell)
    assert not script.exists()
    assert str(script) in removed["removed"]
    if hook_file is not None:
        assert hook_file.read_text(encoding="utf-8") == OTHER
        assert str(hook_file) in removed["unhooked"]


@pytest.mark.usefixtures("home")
def test_uninstall_without_shell_cleans_every_shell():
    scripts = [
        Path(json.loads(run("completion", "install", s, "--json").stdout)["script"])
        for s in ("bash", "zsh", "fish", "powershell")
    ]
    _uninstall()
    assert not any(s.exists() for s in scripts)


@pytest.mark.usefixtures("home")
def test_uninstall_with_nothing_installed():
    removed = _uninstall("bash")
    assert removed == {"removed": [], "unhooked": [], "cache": []}
    text = run("completion", "uninstall", "bash")
    assert text.exit_code == 0
    assert "Nothing to remove" in text.stdout


@pytest.mark.usefixtures("home")
def test_uninstall_deletes_the_cache_and_does_not_rewrite_it():
    from convertly_cli.app import cli
    from convertly_cli.completion import catalog

    assert catalog.refresh(cli)
    folder = cache.cache_path().parent
    (folder / ".completion-abc.tmp").write_text("x", encoding="utf-8")
    removed = _uninstall("bash")
    assert len(removed["cache"]) == 2
    assert not folder.exists() or not any(folder.iterdir())


def test_uninstall_keeps_utf16_crlf_profile_bytes(home):
    profile = home / "Documents" / "PowerShell" / "profile.ps1"
    profile.parent.mkdir(parents=True)
    original = "Set-Alias g git\r\n".encode("utf-16")
    profile.write_bytes(original)
    run("completion", "install", "powershell")
    assert profile.read_bytes() != original
    _uninstall("powershell")
    assert profile.read_bytes() == original


def test_uninstall_removes_a_hook_from_an_older_version(home):
    rc = home / ".bashrc"
    rc.write_text(f"{OTHER}{MARKER}\nsource /old/convertly/completion.bash\n", encoding="utf-8")
    _uninstall("bash")
    assert rc.read_text(encoding="utf-8") == OTHER


def test_install_replaces_an_older_hook_line(home):
    rc = home / ".bashrc"
    rc.write_text(f"{MARKER}\nsource /old/convertly/completion.bash\n", encoding="utf-8")
    data = json.loads(run("completion", "install", "bash", "--json").stdout)
    assert data["hook_added"] is True
    text = rc.read_text(encoding="utf-8")
    assert text.count(MARKER) == 1
    assert "/old/" not in text
    assert data["script"] in text


def test_uninstall_leaves_a_foreign_line_after_the_marker(home):
    rc = home / ".bashrc"
    rc.write_text(f"{MARKER}\nexport EDITOR=vim\n", encoding="utf-8")
    _uninstall("bash")
    assert rc.read_text(encoding="utf-8") == "export EDITOR=vim\n"


# --- Leftovers stay quiet ---------------------------------------------------------------------


def _real_bash():
    found = shutil.which("bash")
    return None if found is None or "system32" in found.lower() else found


needs_bash = pytest.mark.skipif(_real_bash() is None, reason="needs bash")


@needs_bash
def test_bash_hook_line_is_quiet_when_the_script_is_gone(tmp_path):
    from convertly_cli.completion import install

    found = install.hook("bash", tmp_path / "gone" / "completion.bash")
    assert found is not None
    out = subprocess.run(
        [_real_bash(), "-c", found[1]], capture_output=True, text=True, check=False
    )
    assert (out.returncode, out.stderr) == (0, "")


@needs_bash
def test_bash_script_is_quiet_without_convertly(tmp_path):
    body = (
        f"{run('completion', 'show', 'bash').stdout}\n"
        "PATH=/usr/bin:/bin\n"
        'COMP_WORDS=(convertly ""); COMP_CWORD=1\n'
        "_convertly_completion convertly\n"
    )
    out = subprocess.run(
        [_real_bash(), "-c", body], cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert (out.returncode, out.stderr) == (0, "")


def _powershells():
    return [exe for exe in ("pwsh", "powershell") if shutil.which(exe) is not None]


@pytest.mark.skipif(
    sys.platform != "win32" or not _powershells(), reason="needs PowerShell on Windows"
)
def test_powershell_hook_line_is_quiet_when_the_script_is_gone(tmp_path, monkeypatch):
    from convertly_cli.completion import install

    monkeypatch.setattr(install, "powershell_profile", lambda: tmp_path / "p.ps1")
    found = install.hook("powershell", tmp_path / "gone" / "completion.ps1")
    assert found is not None
    for exe in _powershells():
        out = subprocess.run(
            [exe, "-NoProfile", "-NonInteractive", "-Command", found[1]],
            capture_output=True,
            text=True,
            check=False,
        )
        assert out.stderr == "", (exe, out.stderr)
