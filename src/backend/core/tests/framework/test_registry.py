import sys

import pytest

from convertly_core.errors import UnsupportedConversionError
from convertly_core.framework import registry
from convertly_core.framework.requirements import Module

pytestmark = pytest.mark.usefixtures("isolated_registry")


def test_register_and_find(make_converter):
    cls = registry.register(make_converter("dummy", {"png"}, {"jpg"}))
    assert registry.find("PNG", "jpeg") is cls
    assert cls in registry.classes()


def test_find_unknown():
    with pytest.raises(UnsupportedConversionError, match="No conversion from png to mp3"):
        registry.find("png", "mp3")


@pytest.mark.parametrize(
    ("name", "sources", "targets", "error"),
    [
        ("image", {"png"}, {"gif"}, "already registered"),  # duplicate name (registered below)
        ("other", {"png"}, {"jpg"}, "claims pairs"),  # overlapping pair
        ("alias", {"jpeg"}, {"png"}, "non-canonical"),  # non-canonical format
    ],
)
def test_register_rejects(make_converter, name, sources, targets, error):
    registry.register(make_converter("image", {"png"}, {"jpg"}))
    with pytest.raises(ValueError, match=error):
        registry.register(make_converter(name, sources, targets))


def test_register_rejects_abstract():
    from convertly_core.framework.converter import Converter

    class Abstract(Converter):
        name = "abs"
        sources = frozenset({"png"})
        targets = frozenset({"jpg"})

    with pytest.raises(ValueError, match="is abstract"):
        registry.register(Abstract)


def test_supported_and_unavailable(make_converter):
    registry.register(make_converter("ok", {"png"}, {"jpg"}))
    registry.register(
        make_converter("needy", {"png"}, {"gif"}, requires=(Module("no_such_mod_xyz", extra="x"),))
    )
    assert registry.Conversion("png", "jpg", "ok") in registry.supported()
    assert all(c.converter != "needy" for c in registry.supported())
    [u] = [u for u in registry.unavailable() if u.converter == "needy"]
    assert u.reason == "no_such_mod_xyz not installed (install convertly-core[x])"


def test_describe(make_converter):
    cls = registry.register(make_converter("dummy", {"png"}, {"jpg"}))
    assert registry.describe("dummy") == cls.model_json_schema(by_alias=False)
    with pytest.raises(UnsupportedConversionError):
        registry.describe("nope")


def test_loads_converters_package():
    registry.classes()
    assert "convertly_core.converters" in sys.modules


def test_find_unregistered_pair_lists_possible(make_converter):
    registry.register(make_converter("img", {"png"}, {"jpg", "gif"}))
    with pytest.raises(UnsupportedConversionError) as info:
        registry.find("png", "mp3")
    assert (info.value.source, info.value.target) == ("png", "mp3")
    assert info.value.possible == ("gif", "jpg")


def test_find_unknown_name_suggests(make_converter):
    registry.register(make_converter("img", {"png"}, {"jpg"}))
    with pytest.raises(UnsupportedConversionError) as info:
        registry.find("png", "jepg")
    assert info.value.suggestions[0] == "jpg"
    assert info.value.target is None


def test_describe_unknown_converter_suggests(make_converter):
    registry.register(make_converter("image", {"png"}, {"jpg"}))
    with pytest.raises(UnsupportedConversionError) as info:
        registry.describe("imgae")
    assert info.value.suggestions == ("image",)
