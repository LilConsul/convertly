"""Data and tabular binary formats."""

from convertly_core.formats.base import Format


class DataFormat(Format, family="data", label="Data"):
    """Base for tabular and structured data formats."""


class Parquet(DataFormat):
    extensions = (".parquet",)
    mime = "application/vnd.apache.parquet"
    magic = (b"PAR1",)


class Feather(DataFormat):
    label = "Feather"
    extensions = (".feather", ".arrow", ".ipc")
    mime = "application/vnd.apache.arrow.file"
    aliases = ("arrow",)
    magic = (b"ARROW1",)


class Sqlite(DataFormat):
    label = "SQLite"
    extensions = (".sqlite", ".sqlite3", ".db")
    mime = "application/vnd.sqlite3"
    magic = (b"SQLite format 3\x00",)
