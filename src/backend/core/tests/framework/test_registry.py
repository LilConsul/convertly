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


def test_register_leaves_skip_pairs_out(make_converter):
    first = registry.register(make_converter("first", {"png"}, {"jpg"}))
    second = make_converter("second", {"png"}, {"jpg", "gif"})
    second.skip_pairs = frozenset({("png", "jpg")})
    registry.register(second)
    assert registry.find("png", "jpg") is first
    assert registry.find("png", "gif") is second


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
    assert (
        u.reason
        == "no_such_mod_xyz not installed (install: make install-cli, or uv sync in src/backend)"
    )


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


def test_available_names_lists_converters_whose_requirements_are_met(make_converter):
    registry.register(make_converter("zeta", {"png"}, {"jpg"}))
    registry.register(make_converter("alpha", {"jpg"}, {"png"}))
    assert registry.available_names() == ["alpha", "zeta"]


def test_available_names_skips_a_converter_with_a_missing_requirement(make_converter):
    missing = [Module("no_such_module_xyz", extra="ghost")]
    registry.register(make_converter("ghost", {"png"}, {"jpg"}, requires=missing))
    registry.register(make_converter("real", {"jpg"}, {"png"}))
    assert registry.available_names() == ["real"]


def test_conversions_for_expands_names_ignoring_requirements_and_unknown_names(make_converter):
    missing = [Module("no_such_module_xyz", extra="ghost")]
    registry.register(make_converter("ghost", {"png"}, {"jpg", "webp"}, requires=missing))
    registry.register(make_converter("other", {"jpg"}, {"png"}))
    rows = registry.conversions_for(["ghost", "no-such-converter"])
    assert rows == [
        registry.Conversion("png", "jpg", "ghost"),
        registry.Conversion("png", "webp", "ghost"),
    ]
    assert registry.conversions_for([]) == []


def test_requirement_users_groups_converters(make_converter):
    shared = Module("json", extra="x")
    only = Module("os", extra="x")
    registry.register(make_converter("zeta", {"png"}, {"jpg"}, requires=[shared]))
    registry.register(make_converter("alpha", {"jpg"}, {"png"}, requires=[shared, only]))
    assert registry.requirement_users() == {shared: ["alpha", "zeta"], only: ["alpha"]}
