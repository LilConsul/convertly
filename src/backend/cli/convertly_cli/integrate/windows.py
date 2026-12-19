r"""The menu as registry values below `HKCU\Software\Classes`; nothing needs admin rights.

Explorer shows a submenu for a key with an empty `SubCommands` value and a nested `shell` key.
`MultiSelectModel=Player` on the entry and on every target makes one click on several files run
every target once per file. (Microsoft's documented form, a list in `SubCommands`, does not work.)
The entry's `Icon` is the package's `convertly.ico`, by its path in this environment.
"""

import sys
from typing import TYPE_CHECKING, Protocol

from convertly_cli.common.notify import APP_ID, APP_ID_KEY
from convertly_cli.integrate.menu import ICONS, build_menu

if TYPE_CHECKING:
    from pathlib import Path

    from convertly_cli.integrate.installed import Values


TITLE = "Convert with Convertly"
_ASSOCIATIONS = "SystemFileAssociations"
_OTHER = "99other"


class Registry(Protocol):
    """The registry calls the menu needs; keys are paths below a root, compared without case."""

    def exists(self, key: str) -> bool: ...
    def subkeys(self, key: str) -> list[str]: ...
    def values(self, key: str) -> list[str]: ...
    def has_values(self, key: str) -> bool: ...
    def set_value(self, key: str, name: str, text: str) -> None:
        """Set a value; the key and its parents are created."""
        ...

    def delete_value(self, key: str, name: str) -> None: ...
    def delete(self, key: str) -> None:
        """Delete a key that has no subkeys."""
        ...

    def changed(self) -> None:
        """Tell Explorer that file associations changed."""
        ...


def _command(program: Path, *args: str) -> str:
    return " ".join([f'"{program}"', *args])


class WindowsMenu:
    """Writes, removes and finds the menu in a `Registry`."""

    def __init__(self, registry: Registry, command: Path) -> None:
        self._registry = registry
        self._command = command

    def entries(self) -> Values:
        """Every key and value of the menu, from core's formats; none when nothing can be converted."""
        menu = build_menu()
        if not menu:
            return {}
        values: Values = {APP_ID_KEY: {"DisplayName": APP_ID}}
        for extension, entries in menu.items():
            base = rf"{_ASSOCIATIONS}\{extension}\shell\Convertly"
            shell = base + r"\shell"
            values[base] = {
                "Icon": str(ICONS / "convertly.ico"),
                "MUIVerb": TITLE,
                "MultiSelectModel": "Player",
                "SubCommands": "",
            }
            for position, entry in enumerate(entries, start=1):
                key = rf"{shell}\{position:02d}{entry.target}"
                values[key] = {"MUIVerb": entry.label, "MultiSelectModel": "Player"}
                values[key + r"\command"] = {"": _command(self._command, entry.target, '"%1"')}
            values[rf"{shell}\{_OTHER}"] = {"MUIVerb": "Other...", "MultiSelectModel": "Player"}
            values[rf"{shell}\{_OTHER}\command"] = {"": _command(self._command, "--pick", '"%1"')}
        return values

    def write(self, values: Values) -> None:
        """Make the registry hold `values`: new values first, then the stale ones go."""
        for key, named in values.items():
            for name, text in named.items():
                self._registry.set_value(key, name, text)
        self._sweep(values)
        self._registry.changed()

    def remove(self) -> list[str]:
        """Delete every key of ours, and the parents that are left empty; returns the keys."""
        removed = self._sweep({})
        self._registry.changed()
        return removed

    def present(self) -> bool:
        """True if any file extension has our entry; the app ID alone is no menu."""
        return any(self._registry.exists(entry) for entry in self._menu_keys())

    def _menu_keys(self) -> list[str]:
        """Where our entry would be, for every extension the registry knows."""
        extensions = self._registry.subkeys(_ASSOCIATIONS)
        return [rf"{_ASSOCIATIONS}\{ext}\shell\Convertly" for ext in extensions]

    def _tree(self, key: str) -> list[str]:
        """`key` and everything below it that exists, children before parents."""
        if not self._registry.exists(key):
            return []
        below = [k for sub in self._registry.subkeys(key) for k in self._tree(rf"{key}\{sub}")]
        return [*below, key]

    def _sweep(self, wanted: Values) -> list[str]:
        """Delete our keys and values that `wanted` does not have; returns the deleted keys."""
        keep = {key.casefold(): named for key, named in wanted.items()}
        for key in wanted:  # a parent of a wanted key stays, even with no values of its own
            parts = key.casefold().split("\\")
            for i in range(1, len(parts)):
                keep.setdefault("\\".join(parts[:i]), {})
        removed: list[str] = []
        for root in [APP_ID_KEY, *self._menu_keys()]:
            for key in self._tree(root):
                named = keep.get(key.casefold())
                if named is None:
                    self._registry.delete(key)
                    removed.append(key)
                    continue
                kept = {name.casefold() for name in named}
                for name in self._registry.values(key):
                    if name.casefold() not in kept:
                        self._registry.delete_value(key, name)
        removed.extend(self._prune(removed))
        return removed

    def _prune(self, deleted: list[str]) -> list[str]:
        """Delete the parents of `deleted` keys that are left with nothing in them."""
        pruned: list[str] = []
        for key in deleted:
            parent = key.rpartition("\\")[0]
            while parent and self._is_empty(parent):
                self._registry.delete(parent)
                pruned.append(parent)
                parent = parent.rpartition("\\")[0]
        return pruned

    def _is_empty(self, key: str) -> bool:
        registry = self._registry
        return registry.exists(key) and not registry.has_values(key) and not registry.subkeys(key)


if sys.platform == "win32":
    import ctypes
    import winreg

    class WinRegistry:
        r"""The real registry, below `HKCU\<root>`."""

        def __init__(self, root: str = r"Software\Classes") -> None:
            self._root = root

        def _path(self, key: str) -> str:
            return rf"{self._root}\{key}"

        def _open(self, key: str, access: int = winreg.KEY_READ) -> winreg.HKEYType | None:
            try:
                return winreg.OpenKey(winreg.HKEY_CURRENT_USER, self._path(key), 0, access)
            except FileNotFoundError:
                return None

        def exists(self, key: str) -> bool:
            if (handle := self._open(key)) is None:
                return False
            handle.Close()
            return True

        def subkeys(self, key: str) -> list[str]:
            if (handle := self._open(key)) is None:
                return []
            with handle:
                count = winreg.QueryInfoKey(handle)[0]
                return [winreg.EnumKey(handle, i) for i in range(count)]

        def values(self, key: str) -> list[str]:
            if (handle := self._open(key)) is None:
                return []
            with handle:
                count = winreg.QueryInfoKey(handle)[1]
                return [winreg.EnumValue(handle, i)[0] for i in range(count)]

        def has_values(self, key: str) -> bool:
            return bool(self.values(key))

        def set_value(self, key: str, name: str, text: str) -> None:
            with winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER, self._path(key), 0, winreg.KEY_SET_VALUE
            ) as handle:
                winreg.SetValueEx(handle, name, 0, winreg.REG_SZ, text)

        def delete_value(self, key: str, name: str) -> None:
            if (handle := self._open(key, winreg.KEY_SET_VALUE)) is None:
                return
            with handle:
                try:
                    winreg.DeleteValue(handle, name)
                except FileNotFoundError:
                    return

        def delete(self, key: str) -> None:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, self._path(key))

        def changed(self) -> None:
            """`SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST)`."""
            ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
