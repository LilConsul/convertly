"""PowerShell tab completion. Click has bash, zsh and fish; this class adds `powershell`."""

import os
import shlex
from typing import TYPE_CHECKING, ClassVar, override

from click.shell_completion import ShellComplete, add_completion_class

if TYPE_CHECKING:
    from click.shell_completion import CompletionItem

# Works on Windows PowerShell 5.1 too, so no `?:` or `??`. The line up to the cursor goes in
# COMP_WORDS; a path item hands the word to PowerShell's own file name completion.
_SOURCE = """\
Register-ArgumentCompleter -Native -CommandName %(prog_name)s -ScriptBlock {
    param($wordToComplete, $commandAst, $cursorPosition)
    $line = $commandAst.ToString()
    $upTo = $cursorPosition - $commandAst.Extent.StartOffset
    if ($upTo -lt $line.Length) { $line = $line.Substring(0, $upTo) }
    if ($line.Length -lt $upTo) { $line += ' ' }
    $env:COMP_WORDS = $line
    $env:%(complete_var)s = 'powershell_complete'
    try { $items = @(& %(prog_name)s 2>$null) }
    finally { Remove-Item Env:%(complete_var)s, Env:COMP_WORDS -ErrorAction SilentlyContinue }
    foreach ($item in $items) {
        $type, $value, $help = $item -split "`t", 3
        if ($type -eq 'file' -or $type -eq 'dir') {
            [System.Management.Automation.CompletionCompleters]::CompleteFilename($wordToComplete)
        } else {
            if (-not $help) { $help = $value }
            [System.Management.Automation.CompletionResult]::new($value, $value, 'ParameterValue', $help)
        }
    }
}
"""


def split_powershell(line: str) -> list[str]:
    """Split a PowerShell command line: quotes group words, a backtick escapes, a backslash is literal.

    An unclosed quote is not an error: the rest of the line is the last word.
    """
    lex = shlex.shlex(line, posix=True)
    lex.whitespace_split = True
    lex.commenters = ""
    lex.escape = "`"
    lex.escapedquotes = '"'
    words: list[str] = []
    try:
        words.extend(lex)
    except ValueError:
        words.append(lex.token)
    return words


class PowerShellComplete(ShellComplete):
    """Completion for Windows PowerShell 5.1 and PowerShell 7."""

    name: ClassVar[str] = "powershell"
    source_template: ClassVar[str] = _SOURCE

    @override
    def get_completion_args(self) -> tuple[list[str], str]:
        line = os.environ["COMP_WORDS"]
        words = split_powershell(line)[1:]  # the program, however it was typed
        if not words or line[-1:].isspace():
            return words, ""
        return words[:-1], words[-1]

    @override
    def format_completion(self, item: CompletionItem) -> str:
        return f"{item.type}\t{item.value}\t{item.help or ''}"


add_completion_class(PowerShellComplete)
