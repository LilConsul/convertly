"""PowerShell tab completion. Click has bash, zsh and fish; this class adds `powershell`."""

import os
from typing import TYPE_CHECKING, ClassVar, override

from click.shell_completion import ShellComplete, add_completion_class

from convertly_cli.completion.words import Item, format_item, read_args

if TYPE_CHECKING:
    from click.shell_completion import CompletionItem

# Works on Windows PowerShell 5.1 too, so no `?:` or `??`. The line up to the cursor goes in
# COMP_WORDS; a path item hands the word to PowerShell's own file name completion.
_SOURCE = """\
Register-ArgumentCompleter -Native -CommandName %(prog_name)s -ScriptBlock {
    param($wordToComplete, $commandAst, $cursorPosition)
    # A word that can only be a path (and is not an option's value) is completed by PowerShell
    # itself: starting convertly for it costs a Python start-up on every Tab.
    # '[\\\\/]' is the PowerShell regex [\\/]: a backslash or a slash.
    if ($wordToComplete -match '[\\\\/]' -or $wordToComplete -match '^[.~]') {
        $start = $cursorPosition - $wordToComplete.Length
        $before = @($commandAst.CommandElements | Where-Object { $_.Extent.EndOffset -lt $start })
        if ($before.Count -gt 0 -and -not $before[-1].Extent.Text.StartsWith('-')) {
            return [System.Management.Automation.CompletionCompleters]::CompleteFilename($wordToComplete)
        }
    }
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


class PowerShellComplete(ShellComplete):
    """Completion for Windows PowerShell 5.1 and PowerShell 7."""

    name: ClassVar[str] = "powershell"
    source_template: ClassVar[str] = _SOURCE

    @override
    def get_completion_args(self) -> tuple[list[str], str]:
        return read_args("powershell", os.environ)

    @override
    def format_completion(self, item: CompletionItem) -> str:
        return format_item("powershell", Item(item.value, item.type, item.help))


add_completion_class(PowerShellComplete)

__all__ = ["PowerShellComplete"]
