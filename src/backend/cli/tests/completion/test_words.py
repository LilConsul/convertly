"""The shell protocol without Click must read and print exactly what Click's classes do."""

import subprocess
import sys

import pytest
from click.shell_completion import CompletionItem, get_completion_class

import convertly_cli.completion.command  # noqa: F401 - registers our bash and powershell classes
from cli.tests.completion.conftest import env_for, with_env
from convertly_cli.app import cli
from convertly_cli.completion.words import (
    SHELLS,
    Item,
    format_items,
    read_args,
    split_posix,
    split_powershell,
)

LINES = [
    "convertly ",
    "convertly ph",
    'convertly "my ph',
    "convertly x.png -t j",
    "convertly formats --group ",
    "convertly 'a b.png' --to ",
    r"C:\t\convertly.exe C:\a\b.png -t ",
]


@pytest.mark.parametrize("line", LINES)
@pytest.mark.parametrize("shell", SHELLS)
def test_read_args_matches_click(shell, line):
    env = env_for(shell, line)
    comp = get_completion_class(shell)(cli, {}, "convertly", "_CONVERTLY_COMPLETE")
    assert read_args(shell, env) == with_env(env, comp.get_completion_args)


@pytest.mark.parametrize("shell", SHELLS)
def test_format_items_matches_click(shell):
    items = [Item("jpg", help="image"), Item("a:b", help="x\ty\nz"), Item("png"), Item("", "file")]
    comp = get_completion_class(shell)(cli, {}, "convertly", "_CONVERTLY_COMPLETE")
    lines = [
        comp.format_completion(CompletionItem(i.value, type=i.type, help=i.help)) for i in items
    ]
    assert format_items(shell, items) == "\n".join(lines) + "\n"


@pytest.mark.parametrize("shell", SHELLS)
def test_no_items_is_one_newline(shell):
    assert format_items(shell, []) == "\n"


@pytest.mark.parametrize("line", ["a 'b c", 'a "b', "a b\\", "", "a  b "])
def test_split_posix_matches_click(line):
    from click.shell_completion import split_arg_string

    assert split_posix(line) == split_arg_string(line)


def test_split_powershell_keeps_backslashes():
    assert split_powershell(r'convertly C:\a\b.png "x y" `"q') == [
        "convertly",
        r"C:\a\b.png",
        "x y",
        '"q',
    ]


def test_words_imports_no_click():
    code = "import sys, convertly_cli.completion.words; print('click' in sys.modules)"
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert run.stdout.strip() == "False"
