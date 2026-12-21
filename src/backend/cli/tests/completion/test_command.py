import os
import sys

import pytest

from cli.tests.conftest import bash_path, complete, needs_bash, run

SHELLS = ("bash", "zsh", "fish", "powershell")


@pytest.mark.parametrize("shell", SHELLS)
def test_show_prints_a_script(shell):
    r = run("completion", "show", shell)
    assert r.exit_code == 0
    assert "_CONVERTLY_COMPLETE" in r.stdout


def test_zsh_script_loads_compinit_before_compdef():
    src = run("completion", "show", "zsh").stdout
    preamble = src.index("(( $+functions[compdef] ))")
    assert preamble < src.index("compdef _convertly_completion convertly")


def test_zsh_script_keeps_compdef_tag_on_line_one():
    # compinit only reads line 1 of files on $fpath
    assert run("completion", "show", "zsh").stdout.splitlines()[0] == "#compdef convertly"


@pytest.mark.parametrize(
    ("env", "windows", "expected"),
    [
        ({"SHELL": "/bin/zsh"}, False, "zsh"),
        ({"SHELL": "/usr/bin/bash"}, True, "bash"),  # Git Bash on Windows
        ({"SHELL": "/usr/local/bin/fish"}, False, "fish"),
        ({"SHELL": "C:/Program Files/Git/usr/bin/bash.exe"}, True, "bash"),
        ({}, True, "powershell"),
        ({}, False, None),
        ({"SHELL": "/bin/tcsh"}, False, None),
    ],
)
def test_detect_shell(env, windows, expected):
    from convertly_cli.completion.command import detect_shell

    assert detect_shell(env, windows=windows) == expected


def test_shells_constant_matches():
    from convertly_cli.completion import command

    assert command.SHELLS == SHELLS


def test_show_detects_the_shell(monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/bash")
    r = run("completion", "show")
    assert r.exit_code == 0
    assert "complete -o nosort -F" in r.stdout


def test_show_without_detectable_shell_is_usage_error(monkeypatch):
    from convertly_cli.completion import command

    monkeypatch.setattr(command, "detect_shell", lambda _env, **_: None)
    r = run("completion", "show")
    assert r.exit_code == 2
    assert "powershell" in r.output


def test_unknown_shell_argument_is_usage_error():
    assert run("completion", "show", "tcsh").exit_code == 2


def test_completion_completes_its_shells():
    assert {v for _, v in complete("convertly completion show ")} == set(SHELLS)


def test_subcommand_named_completion_is_not_a_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "completion").write_bytes(b"x")
    r = run("completion", "show", "bash")
    assert r.exit_code == 0
    assert "_CONVERTLY_COMPLETE" in r.stdout


@needs_bash
def test_bash_offers_files_and_subcommands_together(tmp_path):
    import subprocess

    stub = tmp_path / "convertly"
    stub.write_text("#!/bin/sh\nprintf 'plain,formats\nfile,\n'\n", newline="\n")
    stub.chmod(0o755)
    (tmp_path / "photo.png").write_bytes(b"x")
    script = run("completion", "show", "bash").stdout
    body = (
        f"{script}\n"
        'export PATH="$PWD:$PATH"\n'
        'COMP_WORDS=(convertly ""); COMP_CWORD=1\n'
        "_convertly_completion convertly 2>/dev/null\n"
        'printf "%s\n" "${COMPREPLY[@]}"\n'
    )
    out = subprocess.run(
        [bash_path(), "-c", body], cwd=tmp_path, capture_output=True, text=True, check=True
    ).stdout.split()
    assert "formats" in out
    assert "photo.png" in out


# Bash 3.2 as macOS ships it, on any bash: `complete` refuses `-o nosort` and there is no `compopt`.
_OLD_BASH = """\
complete() {
    case " $* " in *" nosort "*) echo "complete: nosort: invalid option name" >&2; return 2 ;; esac
    builtin complete "$@"
}
enable -n compopt 2>/dev/null
"""


@needs_bash
def test_bash_script_works_without_nosort_and_compopt(tmp_path):
    import subprocess

    stub = tmp_path / "convertly"
    stub.write_text("#!/bin/sh\nprintf 'plain,formats\nfile,\n'\n", newline="\n")
    stub.chmod(0o755)
    (tmp_path / "photo.png").write_bytes(b"x")
    body = (
        f"{_OLD_BASH}{run('completion', 'show', 'bash').stdout}\n"
        'export PATH="$PWD:$PATH"\n'
        "complete -p convertly\n"
        'COMP_WORDS=(convertly ""); COMP_CWORD=1\n'
        "_convertly_completion convertly\n"
        'printf "%s\n" "${COMPREPLY[@]}"\n'
    )
    out = subprocess.run(
        [bash_path(), "-c", body], cwd=tmp_path, capture_output=True, text=True, check=True
    )
    assert out.stderr == ""
    lines = out.stdout.splitlines()
    assert lines[0] == "complete -F _convertly_completion convertly"
    assert {"formats", "photo.png"} <= set(lines[1:])


@pytest.mark.skipif(sys.platform == "win32", reason="the fake bash is a shell script")
def test_show_bash_does_not_warn_about_an_old_bash(tmp_path, monkeypatch):
    fake = tmp_path / "bash"
    fake.write_text("#!/bin/sh\necho '3.2.57(1)-release'\n", newline="\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    r = run("completion", "show", "bash")
    assert r.exit_code == 0
    assert r.stderr == ""
