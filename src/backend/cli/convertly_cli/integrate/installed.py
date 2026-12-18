"""The right-click menu on this computer: install it, remove it, and keep it current.

`install` leaves a record of the menu it wrote and the Python environment it wrote it from. A later
run compares that record with the menu it would write now, so it never adds a menu nobody asked for
and never touches one that belongs to another environment.

Nothing here knows how a system stores its menu. `current` imports that part when it is needed, so
a run on a computer without the menu only looks for a file.
"""

import contextlib
import json
import logging
import shutil
import site
import sys
import sysconfig
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, Protocol, cast

from convertly_cli.completion.cache import cache_dir, write_json
from convertly_cli.completion.install import data_dir, remove_data_dir

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

type Values = dict[str, dict[str, str]]
"""Each integration defines the keys and values it writes."""

# Bump on any change to the record's shape; an older record is then ignored until `install` runs.
SCHEMA = 1


class NothingToOfferError(Exception):
    """No converter can run here, so the menu would have no formats."""


class Uninstalled(NamedTuple):
    """What `uninstall` did: the entries and files removed, and the cache files still in use."""

    removed: list[str]
    kept: list[str]


class Integration(Protocol):
    """One system's menu."""

    def entries(self) -> Values:
        """The menu as it should be now; empty when no converter can run here."""
        ...

    def write(self, values: Values) -> None:
        """Make the system's menu hold `values` and nothing else of ours."""
        ...

    def remove(self) -> list[str]:
        """Take every entry of ours away, whichever environment wrote it; returns what went."""
        ...

    def present(self) -> bool:
        """True if any file type has our menu."""
        ...


def program() -> Path:
    """The windowless program of this Python environment, which the menu starts.

    `pip install --user` puts it in the user's own scripts folder. That one counts only outside a
    virtual environment: the program there runs the base Python, so from inside one the menu would
    belong to another environment than the record says.
    """
    name = "convertlyw.exe" if sys.platform == "win32" else "convertlyw"
    own = Path(sysconfig.get_path("scripts")) / name
    if own.is_file() or sys.prefix != sys.base_prefix or site.ENABLE_USER_SITE is not True:
        return own
    scheme = sysconfig.get_preferred_scheme("user")
    users = Path(sysconfig.get_path("scripts", scheme)) / name
    return users if users.is_file() else own


def current() -> Integration | None:
    """This system's menu, or None where convertly has none."""
    if sys.platform == "darwin":
        from convertly_cli.integrate.macos import MacMenu

        return MacMenu(Path.home() / "Library" / "Services", program())
    if sys.platform == "win32":
        from convertly_cli.integrate.windows import WindowsMenu, WinRegistry

        return WindowsMenu(WinRegistry(), program())
    return None


def record_path() -> Path:
    """Where `install` notes what it wrote."""
    return data_dir() / "right-click.json"


def log_path() -> Path:
    """Where the runs that the menu starts keep their log."""
    return cache_dir() / "right-click.log"


def install(integration: Integration) -> None:
    """Write the menu, then the record: without a menu there is never a new record.

    Raises:
        NothingToOfferError: no converter can run here; nothing was written.
    """
    entries = integration.entries()
    if not entries:
        raise NothingToOfferError
    _write(integration, entries)


def uninstall(integration: Integration) -> Uninstalled:
    """Remove the menu and every file that belongs to it.

    On Windows a running conversion holds the log or a lock open. The menu is gone by then, so a
    cache file that cannot be deleted is reported and not an error.

    Raises:
        OSError: the record or the menu could not be removed.
    """
    files: list[str] = []
    # First, so that a run never rewrites a menu whose removal failed halfway.
    if _delete(record_path()):
        files.append(str(record_path()))
    entries = integration.remove()
    clicks = cache_dir() / "clicks"
    kept: list[str] = []
    if clicks.is_dir():
        shutil.rmtree(clicks, ignore_errors=True)
        if clicks.is_dir():
            left = sorted(str(path) for path in clicks.rglob("*") if path.is_file())
            kept.extend(left or [str(clicks)])
        else:
            files.append(str(clicks))
    try:
        if _delete(log_path()):
            files.append(str(log_path()))
    except OSError:
        kept.append(str(log_path()))
    remove_data_dir()
    with contextlib.suppress(OSError):  # Tab's catalog is there too
        cache_dir().rmdir()
    return Uninstalled([*entries, *files], kept)


def refresh(integration: Callable[[], Integration | None] = current) -> bool:
    """Rewrite an installed menu if it would differ now; True if it wrote.

    Only this environment's own menu, and only while it is still there. While no converter can run
    (a missing package, a half-finished update) the menu stays as it is. Any error is logged and
    ignored; the record then stays as it was, so the next run tries again.
    """
    try:
        record = _read_record()
        if record is None or record.get("environment") != sys.prefix:
            return False
        menu = integration()
        if menu is None:
            return False
        entries = menu.entries()
        if not entries or entries == record.get("entries") or not menu.present():
            return False
        _write(menu, entries)
    except Exception:
        logger.debug("could not refresh the right-click menu", exc_info=True)
        return False
    return True


def _write(integration: Integration, entries: Values) -> None:
    integration.write(entries)
    record = {"schema": SCHEMA, "environment": sys.prefix, "entries": entries}
    write_json(record_path(), record)


def _read_record() -> dict[str, object] | None:
    """The record, or None when it is missing, broken or from another schema."""
    try:
        data = json.loads(record_path().read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return None
    return cast("dict[str, object]", data)


def _delete(file: Path) -> bool:
    """Delete `file`; False if there is none."""
    try:
        file.unlink()
    except FileNotFoundError:
        return False
    return True
