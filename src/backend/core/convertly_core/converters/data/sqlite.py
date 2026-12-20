"""Reading a SQLite file that came from an upload: read-only, and nothing in it is run."""

import sqlite3
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def open_readonly(path: Path) -> sqlite3.Connection:
    """Open a database that cannot change and that runs nothing it brings along.

    The file is opened read-only and immutable (no journal or lock files, no writes), in defensive
    mode (no writes to the schema), and its schema is not trusted: views, triggers and generated
    columns cannot call SQL functions that might do harm.

    Raises:
        sqlite3.DatabaseError: The file is no database.
    """
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    conn.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)  # noqa: FBT003
    conn.setconfig(sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA, False)  # noqa: FBT003
    return conn


def table_names(conn: sqlite3.Connection) -> list[str]:
    """The names of the tables, not the views, in the order they were created."""
    rows = conn.execute(
        "select name from sqlite_master where type = 'table' and substr(name, 1, 7) != 'sqlite_' "
        "order by rowid"
    )
    return [name for (name,) in rows]
