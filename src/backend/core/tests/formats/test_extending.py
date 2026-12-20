"""Adding a format is one class: it registers itself and detection picks it up."""

from typing import override

import pytest

from convertly_core.formats import (
    CATEGORIES,
    CATEGORY_LABELS,
    FORMATS,
    AudioFormat,
    DocumentFormat,
    Format,
    ImageFormat,
    TextFormat,
    VideoFormat,
    detect_format,
    normalize_format,
)
from convertly_core.formats import base as formats_base


@pytest.fixture(autouse=True)
def restore_formats():
    """Formats defined in a test are removed afterwards."""
    saved_formats = dict(formats_base.FORMATS)
    saved_lookup = dict(formats_base._lookup)
    saved_categories = dict(formats_base.CATEGORIES)
    saved_category_labels = dict(formats_base.CATEGORY_LABELS)
    yield
    formats_base.CATEGORY_LABELS.clear()
    formats_base.CATEGORY_LABELS.update(saved_category_labels)
    formats_base.CATEGORIES.clear()
    formats_base.CATEGORIES.update(saved_categories)
    formats_base.FORMATS.clear()
    formats_base.FORMATS.update(saved_formats)
    formats_base._lookup.clear()
    formats_base._lookup.update(saved_lookup)


def test_new_binary_format_is_registered_and_detected(tmp_path):
    class Farbfeld(ImageFormat):
        extensions = (".ff",)
        mime = "image/x-farbfeld"
        aliases = ("ff",)
        magic = (b"farbfeld",)

    assert FORMATS["farbfeld"] is Farbfeld
    assert normalize_format("FF") == "farbfeld"
    p = tmp_path / "a.bin"
    p.write_bytes(b"farbfeld" + b"\x00" * 16)
    assert detect_format(p) == "farbfeld"


def test_custom_sniff_overrides_magic(tmp_path):
    class Odd(ImageFormat):
        extensions = (".odd",)
        mime = "application/x-odd"

        @classmethod
        @override
        def sniff(cls, head, path):
            return head[2:5] == b"ODD"

    p = tmp_path / "a.bin"
    p.write_bytes(b"\x00\x00ODD" + b"\x00" * 16)
    assert detect_format(p) == "odd"


def test_new_text_format_uses_extension_and_check(tmp_path):
    class Ini(TextFormat):
        extensions = (".ini",)
        mime = "text/x-ini"

        @classmethod
        @override
        def check_text(cls, text):
            if not text.startswith("["):
                raise ValueError("no section")

    good = tmp_path / "a.ini"
    good.write_text("[s]\na = 1\n")
    assert detect_format(good) == "ini"
    bad = tmp_path / "b.ini"
    bad.write_text("a = 1\n")
    from convertly_core.errors import InvalidInputError

    with pytest.raises(InvalidInputError):
        detect_format(bad)


def test_higher_priority_checked_first(tmp_path):
    class Loose(ImageFormat):
        extensions = (".loose",)
        mime = "x/loose"
        magic = (b"AB",)
        priority = 1

    class Strict(ImageFormat):
        extensions = (".strict",)
        mime = "x/strict"
        magic = (b"ABCD",)
        priority = 50

    p = tmp_path / "a.bin"
    p.write_bytes(b"ABCD" + b"\x00" * 16)
    assert detect_format(p) == "strict"


def test_abstract_bases_are_not_registered():
    class Family(Format, abstract=True):
        mime = "x/family"

    assert "family" not in FORMATS


@pytest.mark.parametrize("clash", ["png", "jpeg"])
def test_duplicate_name_or_alias_rejected(clash):
    with pytest.raises(ValueError, match="reuses registered names"):
        type(
            clash.title(),
            (ImageFormat,),
            {"extensions": (".x",), "mime": "x/x", "aliases": (clash,)},
        )


def test_builtin_formats_grouped_by_family():
    from convertly_core.formats import audio, document, image, text, video

    assert FORMATS["png"].__module__ == image.__name__
    assert FORMATS["pdf"].__module__ == document.__name__
    assert FORMATS["mp3"].__module__ == audio.__name__
    assert FORMATS["mp4"].__module__ == video.__name__
    assert FORMATS["json"].__module__ == text.__name__


@pytest.mark.parametrize(
    ("base", "category"),
    [
        (ImageFormat, "image"),
        (AudioFormat, "audio"),
        (VideoFormat, "video"),
        (DocumentFormat, "document"),
        (TextFormat, "text"),
    ],
)
def test_category_comes_from_the_family_base(base, category):
    fmt = type(f"Fam{category.title()}", (base,), {"mime": "x/x"})
    assert fmt.category == category


def test_families_register_their_categories_in_order():
    assert list(CATEGORIES) == ["image", "audio", "video", "document", "archive", "text", "data"]


def test_a_new_family_adds_a_category():
    class FontFormat(Format, family="font"):
        """Base for font formats."""

    class Woff2(FontFormat):
        extensions = (".woff2",)
        mime = "font/woff2"

    assert CATEGORIES["font"] is FontFormat
    assert Woff2.category == "font"
    assert "fontformat" not in FORMATS  # a family is not a format


def test_a_category_belongs_to_one_family():
    with pytest.raises(ValueError, match="image"):

        class Pictures(Format, family="image"):
            pass


def test_format_outside_a_family_is_rejected():
    with pytest.raises(TypeError, match="ImageFormat"):

        class Loner(Format):
            mime = "font/woff2"


def test_label_defaults_to_upper_name():
    class Pict(ImageFormat):
        extensions = (".pict",)

    assert Pict.label == "PICT"


def test_label_override():
    class Sgi(ImageFormat):
        label = "Silicon Graphics"

    assert Sgi.label == "Silicon Graphics"


def test_label_is_not_inherited_from_a_concrete_format():
    from convertly_core.formats.image import Jpg

    class Jfif(Jpg):
        aliases = ()

    assert Jfif.label == "JFIF"


def test_family_label_default_and_override():
    class FontFormat(Format, family="font"):
        """Base for font formats."""

    class ModelFormat(Format, family="model3d", label="3D model"):
        """Base for 3D model formats."""

    assert CATEGORY_LABELS["font"] == "Font"
    assert CATEGORY_LABELS["model3d"] == "3D model"


def test_label_kwarg_needs_a_family():
    with pytest.raises(TypeError, match="family"):

        class Bad(ImageFormat, label="Bad"):
            pass
