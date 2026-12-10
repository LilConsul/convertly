"""A word that can only be a path completes in the shell itself, without starting convertly.

Each test puts a stub `convertly` on PATH that leaves a marker file when it runs, then asks the real
shell to complete a line with the script `completion show` prints.
"""

import shutil
import subprocess
import sys

import pytest

from cli.tests.conftest import run


def _real_bash():
    found = shutil.which("bash")
    return None if found is None or "system32" in found.lower() else found  # not WSL's launcher


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "photo.png").write_bytes(b"x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.png").write_bytes(b"x")
    return tmp_path


def _bash(folder, words):
    stub = folder / "convertly"
    stub.write_text("#!/bin/sh\ntouch ran\nprintf 'plain,formats\\nfile,\\n'\n", newline="\n")
    stub.chmod(0o755)
    quoted = " ".join(f"'{w}'" for w in words)
    body = (
        f"{run('completion', 'show', 'bash').stdout}\n"
        'export PATH="$PWD:$PATH"\n'
        f"COMP_WORDS=({quoted}); COMP_CWORD={len(words) - 1}\n"
        "_convertly_completion convertly 2>/dev/null\n"
        'printf "%s\\n" "${COMPREPLY[@]}"\n'
    )
    out = subprocess.run(
        [_real_bash(), "-c", body], cwd=folder, capture_output=True, text=True, check=True
    )
    return out.stdout.split(), (folder / "ran").exists()


needs_bash = pytest.mark.skipif(_real_bash() is None, reason="needs bash")


@needs_bash
@pytest.mark.parametrize(
    ("word", "expected"), [("./ph", "./photo.png"), ("sub/", "sub/a.png"), ("./", "./photo.png")]
)
def test_bash_completes_a_path_without_convertly(folder, word, expected):
    items, ran = _bash(folder, ["convertly", word])
    assert not ran
    assert any(item.startswith(expected) for item in items)


@needs_bash
@pytest.mark.parametrize(
    "words",
    [["convertly", "ph"], ["convertly", "photo.png", "-o", "./"], ["convertly", ""]],
)
def test_bash_asks_convertly_otherwise(folder, words):
    _, ran = _bash(folder, words)
    assert ran


def _powershells():
    return [exe for exe in ("pwsh", "powershell") if shutil.which(exe) is not None]


def _powershell(exe, folder, line):
    (folder / "convertly.cmd").write_text(
        "@echo off\r\ntype nul > ran\r\necho plain\tformats\t\r\n", newline=""
    )
    script = run("completion", "show", "powershell").stdout
    body = (
        f"Set-Location -LiteralPath '{folder}'\n"
        f"$env:PATH = '{folder};' + $env:PATH\n"
        f"Invoke-Expression @'\n{script}\n'@\n"
        f"$line = '{line}'\n"
        "$r = TabExpansion2 -inputScript $line -cursorColumn $line.Length\n"
        "$r.CompletionMatches | ForEach-Object { $_.CompletionText }\n"
    )
    out = subprocess.run(
        [exe, "-NoProfile", "-NonInteractive", "-Command", body],
        cwd=folder,
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.split(), (folder / "ran").exists()


needs_windows_powershell = pytest.mark.skipif(
    sys.platform != "win32" or not _powershells(), reason="needs PowerShell on Windows"
)


@needs_windows_powershell
@pytest.mark.parametrize(("word", "expected"), [(r".\ph", "photo.png"), ("sub/", "a.png")])
def test_powershell_completes_a_path_without_convertly(folder, word, expected):
    for exe in _powershells():
        (folder / "ran").unlink(missing_ok=True)
        items, ran = _powershell(exe, folder, f"convertly {word}")
        assert not ran, exe
        assert any(item.endswith(expected) for item in items), (exe, items)


@needs_windows_powershell
@pytest.mark.parametrize("line", ["convertly ph", r"convertly photo.png -o .\ "])
def test_powershell_asks_convertly_otherwise(folder, line):
    for exe in _powershells():
        (folder / "ran").unlink(missing_ok=True)
        _, ran = _powershell(exe, folder, line.rstrip())
        assert ran, exe
