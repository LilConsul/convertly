"""The menu is plain data from core: formats, labels and targets are never listed in the CLI."""

import pytest

from convertly_cli.integrate.menu import MAX_TARGETS, Entry, build_menu


def test_jpg_offers_the_other_images():
    menu = build_menu()
    assert [e.target for e in menu[".jpg"]] == ["bmp", "gif", "png", "tiff", "webp"]
    assert menu[".jpeg"] == menu[".jpg"]
    assert Entry("webp", "WebP") in menu[".jpg"]


def test_a_format_is_never_offered_to_itself():
    assert all(e.target != "png" for e in build_menu()[".png"])


@pytest.mark.usefixtures("isolated_registry")
def test_at_most_eight_targets_own_category_first_then_by_name(make_converter):
    from convertly_core.framework import registry

    targets = ["jpg", "gif", "bmp", "webp", "tiff", "pdf", "txt", "md", "docx", "xlsx"]
    registry.register(make_converter("fake", {"png"}, set(targets)))
    entries = build_menu()[".png"]
    assert len(entries) == MAX_TARGETS
    # png's own category (image) first, then the others in category order, each by name
    assert [e.target for e in entries] == [
        *["bmp", "gif", "jpg", "tiff", "webp"],
        *["docx", "pdf", "xlsx"],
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
