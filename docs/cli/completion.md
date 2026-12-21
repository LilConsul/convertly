# convertly completion

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-13 | 2026-12-21 | [Denys Shevchenko](https://github.com/LilConsul) |

`completion` sets up Tab completion for bash, zsh, fish and PowerShell. Once it is on, Tab
completes commands, flags, file paths, the formats a file can become after `-t`, and the options of
the converter you are using.

It has three subcommands:

| Command                           | What it does                                                          |
| --------------------------------- | --------------------------------------------------------------------- |
| `convertly completion install`    | writes the script and adds one line to your shell's start-up file     |
| `convertly completion show`       | prints the script, to load it yourself                                |
| `convertly completion uninstall`  | removes the scripts, their start-up lines and Tab's cache             |

Each takes an optional SHELL: `bash`, `zsh`, `fish` or `powershell`. Left out, `show` and `install`
use the shell in `$SHELL`, or PowerShell on Windows when `$SHELL` is not set; `uninstall` cleans up
every shell.

Bash completion works on Bash 3.2 and newer, so also on the `/bin/bash` that macOS ships. Bash
older than 4.4 completes a little more plainly: items come in alphabetical order instead of
convertly's, and on Bash 3.2 folders get no trailing `/` and spaces in file names are not escaped.
For the full behaviour, install a newer Bash (for example with `brew install bash`) or use zsh, the
default macOS shell. Check your version with `bash --version`.

## Install

```sh
convertly completion install
```

Then restart the shell, or run the command it prints. Running it again is safe: the script is
rewritten and the start-up line is not added twice. Run it again after updating convertly, to get
the newest script.

This is the output for bash on Windows; the home folder is shown as `C:\Users\you`:

```text
Wrote C:\Users\you\AppData\Roaming\convertly\completion.bash
Added to C:\Users\you\.bashrc: if [ -f 'C:\Users\you\AppData\Roaming\convertly\completion.bash' ]; then source 'C:\Users\you\AppData\Roaming\convertly\completion.bash'; fi
Restart your shell or run: source C:\Users\you\AppData\Roaming\convertly\completion.bash
```

The second time the line is already there:

```text
Wrote C:\Users\you\AppData\Roaming\convertly\completion.bash
C:\Users\you\.bashrc already loads it
Restart your shell or run: source C:\Users\you\AppData\Roaming\convertly\completion.bash
```

Where the files go:

| Shell      | Script                                                       | Start-up line in                                   |
| ---------- | ------------------------------------------------------------ | -------------------------------------------------- |
| bash       | `completion.bash` in convertly's app folder                  | `~/.bashrc`                                        |
| zsh        | `completion.zsh` in convertly's app folder                   | `~/.zshrc`                                         |
| fish       | `~/.config/fish/completions/convertly.fish`                  | none: fish loads that folder by itself             |
| powershell | `completion.ps1` in convertly's app folder                   | your profile (`$PROFILE.CurrentUserAllHosts`), PowerShell 7 first, else 5.1 |

convertly's app folder is `%APPDATA%\convertly` on Windows, `~/Library/Application Support/convertly`
on macOS and `~/.config/convertly` elsewhere. The start-up line only loads the script if it exists,
so deleting the script never breaks your shell.

`--json` prints the result as one object:

```json
{"shell": "bash", "script": "C:\\Users\\you\\AppData\\Roaming\\convertly\\completion.bash", "hook_file": "C:\\Users\\you\\.bashrc", "hook_added": false}
```

`hook_file` is `null` for fish, and `hook_added` is `false` when the line was already there.

## Show the script

To load the script your own way (a dotfiles repo, a plugin manager), print it and save it where
your shell reads it:

```sh
convertly completion show bash > ~/.local/share/bash-completion/completions/convertly
convertly completion show zsh > "${fpath[1]}/_convertly"
convertly completion show powershell | Out-String | Invoke-Expression   # this session only
```

When the shell cannot be told, `show` and `install` stop with exit `2`:

```text
Error: cannot tell which shell you use
Name it: convertly completion show bash|zsh|fish|powershell
```

## Uninstall

```sh
convertly completion uninstall
```

It deletes the scripts, takes the convertly lines out of the start-up files (from both PowerShell
profiles) and clears Tab's cache. Name a shell to clean up only that one. For bash:

```text
Removed C:\Users\you\AppData\Roaming\convertly\completion.bash
Removed the convertly lines from C:\Users\you\.bashrc
Removed Tab's cache in C:\Users\you\AppData\Local\convertly
```

With nothing left to remove it prints `Nothing to remove.` With `--json` it prints what it removed:

```json
{"removed": [], "unhooked": [], "cache": []}
```

## How Tab stays fast

Tab answers from a small catalog of commands, formats and options, cached for each Python
environment. It refreshes itself after a `convert` or `formats` run, and `show` and `install` write
it straight away. If a new converter or option does not show up on Tab, run `convertly formats`
once.

The cache lives in `%LOCALAPPDATA%\convertly` on Windows, `~/Library/Caches/convertly` on macOS and
`~/.cache/convertly` elsewhere; `CONVERTLY_CACHE_DIR` overrides it. Its format is in
[Completion cache](../info/completion-cache.md).

In bash and PowerShell, a word that can only be a path (`./ph`, `sub\`, `~/`) completes in the
shell itself, without starting convertly.

Under WSL, install convertly from the Linux disk (a clone in `~`, not `/mnt/c`), or every Tab
reads its code through the slow Windows file bridge.

## Exit codes

| Exit | Meaning                                                                 |
| ---- | ----------------------------------------------------------------------- |
| 0    | done                                                                    |
| 1    | the PowerShell profile could not be found; it suggests `completion show` |
| 2    | usage: an unknown SHELL, or the shell could not be told                 |
| 3    | a file could not be written or changed                                  |

## All flags

From `convertly completion show --help`, `install --help` and `uninstall --help`:

| Command     | Argument                              | Flag           | Description                         |
| ----------- | ------------------------------------- | -------------- | ----------------------------------- |
| `show`      | `[bash\|zsh\|fish\|powershell]`       | `-h`, `--help` | Show this message and exit.         |
| `install`   | `[bash\|zsh\|fish\|powershell]`       | `--json`       | Print the result as JSON on stdout. |
| `uninstall` | `[bash\|zsh\|fish\|powershell]`       | `--json`       | Print the result as JSON on stdout. |

`install` and `uninstall` take `-h`, `--help` too.
