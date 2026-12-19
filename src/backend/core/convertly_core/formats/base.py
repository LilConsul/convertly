"""Format base classes. Every concrete subclass registers itself on definition.

Adding a format is one class: subclass its family (`ImageFormat`, ...), give it extensions
and a MIME type, then either `magic` prefixes or a custom `sniff()`. Text formats subclass
`TextFormat` and are recognized by extension, confirmed by `check_text()`.

Adding a category is one class too: `class FontFormat(Format, family="font")` registers the
category "font"; formats that subclass it belong to it.

Every format and category has a display label for people (`PNG`, `Image`): set `label` on the
format or pass ``label=`` next to ``family=``; the defaults are ``name.upper()`` and
``family.capitalize()``.
"""

from typing import TYPE_CHECKING, Any, ClassVar, override

if TYPE_CHECKING:
    from pathlib import Path


CATEGORIES: dict[str, type[Format]] = {}
"""Category name -> its family base, in the order the families are defined.

`convertly formats` and the API group formats by category in this order.
"""

CATEGORY_LABELS: dict[str, str] = {}
"""Category name -> its display label (``"image"`` -> ``"Image"``), in `CATEGORIES` order."""

FORMATS: dict[str, type[Format]] = {}
_lookup: dict[str, str] = {}  # name or alias -> canonical name


class Format:
    """A file format. Concrete subclasses register themselves in `FORMATS`.

    Pass ``abstract=True`` in the class statement for a shared base that should not be
    registered, e.g. ``class ZipFormat(Format, abstract=True)``.

    Attributes:
        name: Canonical name. Defaults to the lowercased class name.
        label: Display name in its official spelling (``JPEG``, ``WebP``). Defaults to
            ``name.upper()``; not inherited from a concrete parent format.
        extensions: File extensions, with the leading dot.
        saved_as: Extension of the files convertly writes, without the dot. Defaults to the name;
            set it when programs expect another one (ALAC is saved as ``.m4a``).
        mime: MIME type.
        aliases: Other names users may type (``jpeg`` for ``jpg``).
        category: What kind of file it is (image, audio, ...), set by the family base the
            format subclasses (see `CATEGORIES`).
        compressed: True if the data is already compressed, so zipping stores it as-is.
        magic: File prefixes that identify the format; used by the default `sniff`.
        priority: Detection order, highest first. Lower it for loose checks.
    """

    name: ClassVar[str]
    label: ClassVar[str]
    extensions: ClassVar[tuple[str, ...]] = ()
    saved_as: ClassVar[str]
    mime: ClassVar[str] = "application/octet-stream"
    aliases: ClassVar[tuple[str, ...]] = ()
    category: ClassVar[str]
    compressed: ClassVar[bool] = True
    magic: ClassVar[tuple[bytes, ...]] = ()
    priority: ClassVar[int] = 10

    def __init_subclass__(
        cls,
        *,
        abstract: bool = False,
        family: str | None = None,
        label: str | None = None,
        **kwargs: Any,
    ) -> None:
        """Register the subclass as a format, or with `family` as a new category.

        Args:
            abstract: A shared base that is not a format itself.
            family: Make this class the base of a new category with this name.
            label: The category's display label, with `family`. Defaults to
                ``family.capitalize()``.
            **kwargs: Passed on to `object.__init_subclass__`.

        Raises:
            TypeError: If a format does not subclass a family, so it has no category, or
                `label` is given without `family`.
            ValueError: If the name or an alias is already registered, or the category is.
        """
        super().__init_subclass__(**kwargs)
        if family is not None:
            _add_family(cls, family, label)
            return
        if label is not None:
            raise TypeError(
                f"{cls.__name__}: label= in the class statement needs family=; "
                "set a format's label as a class attribute"
            )
        if abstract:
            return
        if not hasattr(cls, "category"):
            families = ", ".join(base.__name__ for base in CATEGORIES.values())
            raise TypeError(f"Format {cls.__name__} must subclass a family: {families}")
        cls.name = cls.__dict__.get("name", cls.__name__.lower())
        cls.label = cls.__dict__.get("label", cls.name.upper())
        cls.saved_as = cls.__dict__.get("saved_as", cls.name)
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


def _add_family(cls: type[Format], category: str, label: str | None) -> None:
    if category in CATEGORIES:
        raise ValueError(f"Category {category} already belongs to {CATEGORIES[category].__name__}")
    cls.category = category
    CATEGORIES[category] = cls
    CATEGORY_LABELS[category] = label or category.capitalize()


class ImageFormat(Format, family="image"):
    """Base for image formats."""


class AudioFormat(Format, family="audio"):
    """Base for audio formats."""


class VideoFormat(Format, family="video"):
    """Base for video formats."""


class DocumentFormat(Format, family="document"):
    """Base for document formats (pdf, office files)."""


class ArchiveFormat(Format, family="archive"):
    """Base for archive formats (zip, tar, ...)."""


class TextFormat(Format, family="text"):
    """Base for text formats: chosen by extension, then confirmed by content.

    Attributes:
        legacy_encodings: Files may be in a legacy 8-bit encoding (cp1251, ...) that only the
            converter can decode, once told which. Content that is not valid UTF-8 is then
            checked as Latin-1, which keeps the ASCII structure intact.
    """

    compressed = False
    legacy_encodings: ClassVar[bool] = False

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return False

    @classmethod
    def check_text(cls, text: str) -> None:
        """Validate decoded file content. The default accepts any text.

        Args:
            text: The whole file, decoded by its byte-order mark (UTF-8 without one), or as
                Latin-1 when it is not UTF-8 and `legacy_encodings` is set.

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
