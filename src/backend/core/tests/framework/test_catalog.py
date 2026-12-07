import pytest

from convertly_core.framework import catalog, registry
from convertly_core.framework.requirements import Module


@pytest.mark.usefixtures("isolated_registry")
def test_targets_for_lists_available_first(make_converter):
    registry.register(make_converter("img", {"png"}, {"jpg", "gif"}))
    registry.register(
        make_converter("vid", {"png"}, {"mp4"}, requires=(Module("nope_mod", extra="x"),))
    )
    got = catalog.targets_for("PNG")
    assert [t.format for t in got] == ["gif", "jpg", "mp4"]
    assert got[-1].reason is not None
    assert not got[-1].available
    assert got[0].available


def test_targets_for_unknown_source_is_empty():
    assert catalog.targets_for("nonsense") == []


@pytest.mark.usefixtures("isolated_registry")
def test_targets_for_keeps_same_format(make_converter):
    registry.register(make_converter("img", {"png"}, {"png", "jpg"}))
    assert [t.format for t in catalog.targets_for("png")] == ["jpg", "png"]


@pytest.mark.usefixtures("isolated_registry")
def test_sources_for(make_converter):
    registry.register(make_converter("img", {"png", "bmp"}, {"jpg"}))
    assert [t.format for t in catalog.sources_for("jpeg")] == ["bmp", "png"]


def test_format_names_include_aliases():
    names = catalog.format_names()
    assert names["jpeg"] == "jpg"
    assert names["jpg"] == "jpg"
    assert names["tif"] == "tiff"


@pytest.mark.parametrize(
    ("typed", "first"), [("jepg", "jpg"), ("pnng", "png"), (".PNG", "png"), ("tifff", "tiff")]
)
def test_suggest_format(typed, first):
    assert catalog.suggest_format(typed)[0] == first


def test_suggest_format_dedupes_aliases():
    got = catalog.suggest_format("jpe")
    assert got.count("jpg") == 1


def test_suggest_format_nothing_close():
    assert catalog.suggest_format("zzzzzzzz") == []


def test_suggest_format_known_name_only_drops_dot_and_case():
    assert catalog.suggest_format(".PNG") == ["png"]
