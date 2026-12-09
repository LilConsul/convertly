"""Format base classes. Every concrete subclass registers itself on definition.

Adding a format is one class: give it extensions and a MIME type, then either `magic`
prefixes or a custom `sniff()`. Text formats subclass `TextFormat` and are recognized by
extension, confirmed by `check_text()`.
"""

from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar, override

if TYPE_CHECKING:
    from pathlib import Path


class Category(StrEnum):
    """What kind of file a format holds. `convertly formats` groups rows by it.

    A format's category comes from its MIME type (see `_MIME_CATEGORIES`); the enum fixes the
    names and the order of the groups, which the table, `--group` and the API share.
    """

    IMAGE = "image"
    AUDIO = "audio"
    VIDEO = "video"
    DOCUMENT = "document"
    TEXT = "text"


# The MIME top-level type -> category. "application" holds the documents (pdf, docx, odt);
# the rare application/* type that is plain text (json) is a `TextFormat`, which sets TEXT.
_MIME_CATEGORIES = {
    "image": Category.IMAGE,
    "audio": Category.AUDIO,
    "video": Category.VIDEO,
    "text": Category.TEXT,
    "application": Category.DOCUMENT,
}


FORMATS: dict[str, type[Format]] = {}
_lookup: dict[str, str] = {}  # name or alias -> canonical name


class Format:
    """A file format. Concrete subclasses register themselves in `FORMATS`.

    Pass ``abstract=True`` in the class statement for a shared base that should not be
    registered, e.g. ``class ZipFormat(Format, abstract=True)``.

    Attributes:
        name: Canonical name. Defaults to the lowercased class name.
        extensions: File extensions, with the leading dot.
        mime: MIME type.
        aliases: Other names users may type (``jpeg`` for ``jpg``).
        category: What kind of file it is (image, audio, ...). Taken from the MIME type
            (`image/png` is an image, `application/pdf` a document) unless the class sets it.
        compressed: True if the data is already compressed, so zipping stores it as-is.
        magic: File prefixes that identify the format; used by the default `sniff`.
        priority: Detection order, highest first. Lower it for loose checks.
    """

    name: ClassVar[str]
    extensions: ClassVar[tuple[str, ...]] = ()
    mime: ClassVar[str] = "application/octet-stream"
    aliases: ClassVar[tuple[str, ...]] = ()
    category: ClassVar[Category]
    compressed: ClassVar[bool] = True
    magic: ClassVar[tuple[bytes, ...]] = ()
    priority: ClassVar[int] = 10

    def __init_subclass__(cls, *, abstract: bool = False, **kwargs: Any) -> None:
        """Register the subclass unless it is abstract.

        Raises:
            TypeError: If the category is neither set nor clear from the MIME type.
            ValueError: If the name or an alias is already registered.
        """
        super().__init_subclass__(**kwargs)
        if abstract:
            return
        cls.category = _category_of(cls)
        cls.name = cls.__dict__.get("name", cls.__name__.lower())
        keys = (cls.name, *cls.aliases)
        taken = [k for k in keys if k in _lookup]
        if taken:
            raise ValueError(f"Format {cls.__name__} reuses registered names: {taken}")
        FORMATS[cls.name] = cls
        _lookup.update(dict.fromkeys(keys, cls.name))

    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:  # noqa: ARG003 - `path` is for subclasses
        """Tell whether a file is in this format.

        Args:
            head: The first bytes of the file (up to 4 KB).
            path: The file itself, for formats that must look further (ZIP containers).

        Returns:
            True if the file is in this format. The default checks `magic` prefixes.
        """
        return any(head.startswith(m) for m in cls.magic)


def _category_of(cls: type[Format]) -> Category:
    """The category the class sets, or the one its MIME type's top-level type names."""
    if isinstance(category := getattr(cls, "category", None), Category):
        return category
    major = cls.mime.partition("/")[0]
    if major not in _MIME_CATEGORIES:
        known = ", ".join(_MIME_CATEGORIES)
        raise TypeError(
            f"Format {cls.__name__}: {cls.mime} is not one of {known}/*, so set category"
        )
    return _MIME_CATEGORIES[major]


class TextFormat(Format, abstract=True):
    """A text format: chosen by extension, then confirmed by content."""

    compressed = False
    category = Category.TEXT

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return False

    @classmethod
    def check_text(cls, text: str) -> None:
        """Validate decoded file content. The default accepts any UTF-8 text.

        Args:
            text: The whole file, decoded as UTF-8.

        Raises:
            ValueError: If `text` is not valid for this format.
        """


def normalize_format(value: str) -> str:
    """Resolve a user-typed format name.

    Args:
        value: A name or alias, in any case and with surrounding spaces (``" JPEG "``).

    Returns:
        The canonical name (``"jpg"``).

    Raises:
        ValueError: If no registered format has that name or alias.
    """
    try:
        return _lookup[value.strip().lower()]
    except KeyError:
        raise ValueError(f"Unknown format {value!r}") from None
