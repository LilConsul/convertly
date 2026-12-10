import json
import shlex
from pathlib import Path

import pytest

from cli.tests.conftest import complete, run

MARKER = "# convertly completion"


@pytest.fixture
def home(tmp_path, monkeypatch):
    from convertly_cli.completion import install

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(install, "data_dir", lambda: tmp_path / "data")
    profile = tmp_path / "Documents" / "PowerShell" / "profile.ps1"
    monkeypatch.setattr(install, "powershell_profile", lambda: profile)
    return tmp_path


@pytest.mark.usefixtures("home")
@pytest.mark.parametrize("shell", ["bash", "zsh", "powershell"])
def test_install_writes_script_and_hook_once(shell):
    first = run("completion", "install", shell, "--json")
    assert first.exit_code == 0, first.output
    data = json.loads(first.stdout)
    assert data["shell"] == shell
    assert "_CONVERTLY_COMPLETE" in Path(data["script"]).read_text(encoding="utf-8")
    assert data["hook_added"] is True
    hook_file = Path(data["hook_file"])
    hook = hook_file.read_text(encoding="utf-8")
    assert data["script"] in hook.replace("''", "'")
    second = json.loads(run("completion", "install", shell, "--json").stdout)
    assert second["hook_added"] is False
    assert hook_file.read_text(encoding="utf-8") == hook
    assert hook.count(MARKER) == 1


@pytest.mark.usefixtures("home")
def test_install_writes_lf():
    data = json.loads(run("completion", "install", "bash", "--json").stdout)
    assert b"\r\n" not in Path(data["script"]).read_bytes()
    assert b"\r\n" not in Path(data["hook_file"]).read_bytes()


def test_fish_needs_no_hook(home):
    data = json.loads(run("completion", "install", "fish", "--json").stdout)
    assert Path(data["script"]) == home / ".config" / "fish" / "completions" / "convertly.fish"
    assert Path(data["script"]).is_file()
    assert data["hook_file"] is None
    assert data["hook_added"] is False


def test_fish_follows_xdg_config_home(home, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "xdg"))
    data = json.loads(run("completion", "install", "fish", "--json").stdout)
    assert Path(data["script"]) == home / "xdg" / "fish" / "completions" / "convertly.fish"
    assert Path(data["script"]).is_file()


def test_fish_ignores_relative_xdg_config_home(home, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative/config")
    data = json.loads(run("completion", "install", "fish", "--json").stdout)
    assert Path(data["script"]) == home / ".config" / "fish" / "completions" / "convertly.fish"


def test_text_output_names_files_and_line(home):
    r = run("completion", "install", "bash")
    assert r.exit_code == 0
    assert f"Wrote {home / 'data' / 'completion.bash'}" in r.stdout
    assert "Added to" in r.stdout
    assert "source " in r.stdout
    assert "Restart your shell or run: source " in r.stdout
    again = run("completion", "install", "bash").stdout
    assert "already loads it" in again


def test_hook_line_quotes_awkward_paths(monkeypatch, tmp_path):
    from convertly_cli.completion import install

    script = Path("/x/O'Brien dir/c.bash")
    found = install.hook("bash", script)
    assert found is not None
    _file, line = found
    assert shlex.split(line) == [
        "if",
        "[",
        "-f",
        str(script),
        "];",
        "then",
        "source",
        str(script) + ";",
        "fi",
    ]
    monkeypatch.setattr(install, "powershell_profile", lambda: tmp_path / "p.ps1")
    found = install.hook("powershell", Path("C:/Users/O'Brien/c.ps1"))
    assert found is not None
    _file, line = found
    quoted = f"'{Path("C:/Users/O'Brien/c.ps1")}'".replace("O'B", "O''B")
    assert line == f"if (Test-Path -LiteralPath {quoted}) {{ . {quoted} }}"


def test_append_keeps_utf16_and_crlf(tmp_path):
    from convertly_cli.completion.install import append_hook

    f = tmp_path / "profile.ps1"
    f.write_bytes("Set-Alias x y\r\n".encode("utf-16"))
    assert append_hook(f, ". 'c.ps1'") is True
    assert f.read_bytes().decode("utf-16") == f"Set-Alias x y\r\n{MARKER}\r\n. 'c.ps1'\r\n"


def test_append_keeps_utf8_bom(tmp_path):
    from convertly_cli.completion.install import append_hook

    f = tmp_path / "profile.ps1"
    f.write_bytes(b"\xef\xbb\xbfSet-Alias x y\n")
    append_hook(f, ". 'c.ps1'")
    assert f.read_bytes() == f"\ufeffSet-Alias x y\n{MARKER}\n. 'c.ps1'\n".encode()


def test_append_adds_newline_to_unterminated_file(tmp_path):
    from convertly_cli.completion.install import append_hook

    f = tmp_path / ".bashrc"
    f.write_bytes(b"alias ll=ls")
    append_hook(f, "source c.bash")
    assert f.read_bytes() == f"alias ll=ls\n{MARKER}\nsource c.bash\n".encode()


def test_append_creates_missing_file_and_folders(tmp_path):
    from convertly_cli.completion.install import append_hook

    f = tmp_path / "a" / "b" / ".bashrc"
    assert append_hook(f, "source c.bash") is True
    assert f.read_bytes() == f"{MARKER}\nsource c.bash\n".encode()


def test_new_powershell_profile_gets_a_bom(tmp_path):
    # Windows PowerShell 5.1 reads a BOM-less .ps1 in the ANSI code page
    from convertly_cli.completion.install import append_hook

    f = tmp_path / "profile.ps1"
    append_hook(f, ". 'C:\\Users\\Dé\\c.ps1'")
    assert f.read_bytes() == f"\ufeff{MARKER}\n. 'C:\\Users\\Dé\\c.ps1'\n".encode()


def test_append_to_ansi_file_keeps_its_bytes(tmp_path):
    from convertly_cli.completion.install import append_hook

    f = tmp_path / "profile.ps1"
    f.write_bytes(b"# caf\xe9\r\n")
    assert append_hook(f, ". 'c.ps1'") is True
    assert f.read_bytes() == b"# caf\xe9\r\n" + f"{MARKER}\r\n. 'c.ps1'\r\n".encode()


def test_non_ascii_line_into_ansi_file_is_refused(tmp_path):
    from convertly_cli.completion.install import HookError, append_hook

    f = tmp_path / "profile.ps1"
    f.write_bytes(b"# caf\xe9\n")
    with pytest.raises(HookError):
        append_hook(f, ". 'C:\\Users\\Dé\\c.ps1'")
    assert f.read_bytes() == b"# caf\xe9\n"


def test_unreadable_profile_is_an_error_naming_it(home, monkeypatch):
    from convertly_cli.completion import install

    profile = home / "profile.ps1"
    profile.write_bytes(b"# caf\xe9\n")
    monkeypatch.setattr(install, "powershell_profile", lambda: profile)
    monkeypatch.setattr(install, "data_dir", lambda: home / "dé")
    r = run("completion", "install", "powershell")
    assert r.exit_code == 1
    assert "profile.ps1" in r.output
    assert "completion show powershell" in r.output


@pytest.mark.parametrize("exe", ["pwsh", "powershell"])
def test_powershell_output_is_read_as_utf8(exe):
    import shutil

    from convertly_cli.completion.install import powershell_eval

    if shutil.which(exe) is None:
        pytest.skip(f"{exe} is not installed")
    assert powershell_eval(exe, "[string][char]0x0414 + [char]0x00e9") == "Дé"


@pytest.mark.usefixtures("home")
def test_missing_powershell_profile_is_an_error(monkeypatch):
    from convertly_cli.completion import install

    monkeypatch.setattr(install, "powershell_profile", lambda: None)
    r = run("completion", "install", "powershell")
    assert r.exit_code == 1
    assert "PowerShell profile" in r.output
    assert "completion show powershell" in r.output


def test_completion_completes_install_too():
    assert {v for _, v in complete("convertly completion ")} >= {"show", "install"}
