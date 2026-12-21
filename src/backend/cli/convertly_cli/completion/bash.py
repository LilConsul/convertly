"""Bash tab completion that can offer paths and words together.

Click's own bash script empties the list when it sees a path item, so `convertly <TAB>` would
show files but not the subcommands. This one adds the matching paths to the words instead, and
completes a word that can only be a path (`./ph`, `sub/`) without starting convertly at all.
"""

from typing import ClassVar, override

from click.shell_completion import BashComplete, ShellComplete, add_completion_class

_SOURCE = """\
%(complete_func)s() {
    local IFS=$'\\n'
    local response

    # `compopt -o filenames` (a trailing / on folders, escaped spaces) needs bash 4.0: on an older
    # bash it fails quietly and paths still complete, only plainer.

    # A word that can only be a path (and is not an option's value) is completed by bash itself:
    # starting convertly for it costs a Python start-up on every Tab.
    # '~'* is quoted so bash compares a literal ~ instead of expanding it to $HOME.
    local cur="${COMP_WORDS[COMP_CWORD]}" prev="${COMP_WORDS[COMP_CWORD-1]}"
    if [[ ( $cur == */* || $cur == .* || $cur == '~'* ) && $prev != -* ]]; then
        compopt -o filenames 2>/dev/null
        COMPREPLY=($(compgen -f -- "$cur"))
        return 0
    fi
    # Left behind after convertly was removed: offer nothing rather than print an error.
    command -v "$1" >/dev/null 2>&1 || return 0

    response=$(env COMP_WORDS="${COMP_WORDS[*]}" COMP_CWORD=$COMP_CWORD \
%(complete_var)s=bash_complete $1)

    for completion in $response; do
        IFS=',' read type value <<< "$completion"

        if [[ $type == 'dir' ]]; then
            compopt -o filenames 2>/dev/null
            COMPREPLY+=($(compgen -d -- "$value"))
        elif [[ $type == 'file' ]]; then
            compopt -o filenames 2>/dev/null
            COMPREPLY+=($(compgen -f -- "$value"))
        elif [[ $type == 'plain' ]]; then
            COMPREPLY+=($value)
        fi
    done

    return 0
}

%(complete_func)s_setup() {
    # nosort keeps convertly's order and needs bash 4.4; an older bash (macOS /bin/bash is 3.2)
    # refuses it, so register without it there and let bash sort the items.
    complete -o nosort -F %(complete_func)s %(prog_name)s 2>/dev/null ||
        complete -F %(complete_func)s %(prog_name)s
}

%(complete_func)s_setup;
"""


class MixedBashComplete(BashComplete):
    """Click's bash completion, with path items added to the other items rather than replacing them."""

    source_template: ClassVar[str] = _SOURCE

    @override
    def source(self) -> str:
        """The script, without Click's warning that bash older than 4.4 is unsupported: ours runs on 3.2."""
        return ShellComplete.source(self)


add_completion_class(MixedBashComplete)
