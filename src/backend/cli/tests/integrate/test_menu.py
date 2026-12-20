"""The menu is plain data from core: formats, labels and targets are never listed in the CLI."""

import pytest

from convertly_cli.integrate.menu import MAX_TARGETS, build_menu
from convertly_core.framework.catalog import catalog


def test_jpeg_alias_has_the_same_shortcuts():
    menu = build_menu()
    assert len(menu[".jpg"]) == MAX_TARGETS
    jpeg = next(row for row in catalog().formats if row.format == "jpg")
    available = {t.format: t.label for t in jpeg.targets if t.available}
    assert all(available[e.target] == e.label for e in menu[".jpg"])
    assert menu[".jpeg"] == menu[".jpg"]


@pytest.mark.usefixtures("isolated_registry")
def test_typescript_files_get_no_video_menu(make_converter):
    from convertly_core.framework import registry

    registry.register(make_converter("fake", {"ts"}, {"mp4"}))
    menu = build_menu()
    assert ".ts" not in menu
    assert ".mts" in menu  # what cameras write


def test_a_format_is_never_offered_to_itself():
    assert all(e.target != "png" for e in build_menu()[".png"])


@pytest.mark.usefixtures("isolated_registry")
def test_at_most_eight_targets_own_category_first_then_by_name(make_converter):
    from convertly_core.framework import registry

    targets = ["jpg", "gif", "bmp", "webp", "tiff", "pdf", "txt", "md", "docx", "xlsx"]
    registry.register(make_converter("fake", {"png"}, set(targets)))
    entries = build_menu()[".png"]
    assert len(entries) == MAX_TARGETS
    # png's own category (image) first, then everything else, all by name
    assert [e.target for e in entries] == [
        *["bmp", "gif", "jpg", "tiff", "webp"],
        *["docx", "md", "pdf"],
    ]


@pytest.mark.usefixtures("isolated_registry")
def test_a_converter_with_a_missing_requirement_adds_nothing(make_converter):
    from convertly_core.framework import registry
    from convertly_core.framework.requirements import Program

    registry.register(
        make_converter("fake", {"png"}, {"jpg"}, requires=[Program("no-such-tool-xyz")])
    )
    assert build_menu() == {}


@pytest.mark.usefixtures("isolated_registry")
def test_a_format_without_targets_has_no_key(make_converter):
    from convertly_core.framework import registry

    registry.register(make_converter("fake", {"png"}, {"png"}))
    assert build_menu() == {}


@pytest.mark.usefixtures("isolated_registry")
def test_a_shared_extension_goes_to_the_first_format_with_targets(monkeypatch, make_converter):
    from convertly_core.formats import FORMATS
    from convertly_core.framework import registry

    monkeypatch.setattr(FORMATS["png"], "extensions", (".png", ".jpg"))  # jpg shares ".jpg"
    registry.register(make_converter("from_png", {"png"}, {"bmp"}))
    # The catalog lists jpg before png, but jpg has no targets yet: png keeps the extension.
    assert [e.target for e in build_menu()[".jpg"]] == ["bmp"]
    registry.register(make_converter("from_jpg", {"jpg"}, {"gif"}))
    menu = build_menu()
    assert [e.target for e in menu[".jpg"]] == ["gif"]
    assert [e.target for e in menu[".png"]] == ["bmp"]


@pytest.mark.usefixtures("isolated_registry")
def test_common_entries_are_shared_and_not_cut(make_converter):
    from convertly_core.framework import registry

    targets = ["bmp", "gif", "png", "tiff", "pdf", "txt", "md", "docx", "xlsx", "webp"]
    registry.register(make_converter("jpg", {"jpg"}, set(targets)))
    registry.register(make_converter("webp", {"webp"}, set(targets)))

    from convertly_cli.integrate.menu import common_entries

    entries = common_entries(("jpg", "webp"))
    assert len(entries) > 8
    assert all(entry.target not in {"jpg", "webp"} for entry in entries)
