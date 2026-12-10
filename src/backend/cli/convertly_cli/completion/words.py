"""The completion protocol of each shell, with no Click: how the line arrives and how items go back.

The fast path (`fast.py`) answers before Click is imported, so it cannot use Click's
`ShellComplete` classes. These functions copy what those classes do; tests compare the two.
"""

import shlex
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

SHELLS: tuple[str, ...] = ("bash", "zsh", "fish", "powershell")
# The environment variable the shell scripts set to ask `convertly` for completions.
COMPLETE_VAR = "_CONVERTLY_COMPLETE"


class Item(NamedTuple):
    """One completion: like Click's `CompletionItem`. `type` "file" or "dir" asks the shell for paths.

    A NamedTuple, not a dataclass: `dataclasses` costs ~70 ms of a Windows Tab.
    """

    value: str
    type: str = "plain"
    help: str | None = None


def _split(line: str, *, escape: str | None) -> list[str]:
    """Split like a shell; an unclosed quote or a trailing escape keeps the partial word."""
    lex = shlex.shlex(line, posix=True)
    lex.whitespace_split = True
    lex.commenters = ""
    if escape is not None:
        lex.escape = escape
        lex.escapedquotes = '"'
    words: list[str] = []
    try:
        words.extend(lex)
    except ValueError:
        words.append(lex.token)
    return words


def split_posix(line: str) -> list[str]:
    """Split a bash, zsh or fish line: Click's `split_arg_string`."""
    return _split(line, escape=None)


def split_powershell(line: str) -> list[str]:
    """Split a PowerShell command line: quotes group words, a backtick escapes, a backslash is literal.

    An unclosed quote is not an error: the rest of the line is the last word.
    """
    return _split(line, escape="`")


def read_args(shell: str, env: Mapping[str, str]) -> tuple[list[str], str]:
    """The completed words after the program, and the word being completed, as `shell` sends them."""
    line = env["COMP_WORDS"]
    if shell == "powershell":
        words = split_powershell(line)[1:]  # the program, however it was typed
        if not words or line[-1:].isspace():
            return words, ""
        return words[:-1], words[-1]
    words = split_posix(line)
    if shell == "fish":
        incomplete = env["COMP_CWORD"]
        if incomplete:
            incomplete = split_posix(incomplete)[0]
        args = words[1:]
        if incomplete and args and args[-1] == incomplete:
            args.pop()
        return args, incomplete
    cword = int(env["COMP_CWORD"])
    return words[1:cword], words[cword] if cword < len(words) else ""


def format_item(shell: str, item: Item) -> str:
    """One item as `shell`'s script reads it (Click's `format_completion`, ours for PowerShell)."""
    match shell:
        case "bash":
            return f"{item.type},{item.value}"
        case "zsh":
            help_ = item.help or "_"
            value = item.value.replace(":", r"\:") if help_ != "_" else item.value
            return f"{item.type}\n{value}\n{help_}"
        case "fish":
            help_ = (item.help or "").replace("\n", "\\n").replace("\t", " ")
            if help_:
                return f"{item.type},{item.value}\t{help_}"
            return f"{item.type},{item.value}"
        case _:
            return f"{item.type}\t{item.value}\t{item.help or ''}"


def format_items(shell: str, items: Sequence[Item]) -> str:
    """The whole answer, as Click prints it: one item per line and a final newline."""
    return "\n".join(format_item(shell, item) for item in items) + "\n"
