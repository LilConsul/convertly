from typing import Annotated, Literal

import pytest
from pydantic import Field

from convertly_core.errors import UnsupportedConversionError
from convertly_core.formats import CATEGORIES
from convertly_core.framework import catalog, registry
from convertly_core.framework.catalog_schemas import Catalog, ChoiceInfo
from convertly_core.framework.options import choice_labels, only_for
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


@pytest.mark.usefixtures("isolated_registry")
def test_catalog_rows(make_converter):
    registry.register(make_converter("img", {"png", "jpg"}, {"png", "jpg", "gif"}))
    registry.register(
        make_converter("vid", {"png"}, {"mp4"}, requires=(Module("nope_mod", extra="x"),))
    )
    cat = catalog.catalog()
    assert [r.format for r in cat.formats] == ["jpg", "png"]
    png = next(r for r in cat.formats if r.format == "png")
    assert png.category == "image"
    assert png.mime == "image/png"
    assert png.extensions == [".png"]
    assert [t.format for t in png.targets] == ["gif", "jpg", "png", "mp4"]
    assert png.targets[-1].available is False
    assert "nope_mod" in (png.targets[-1].reason or "")
    assert png.targets[0].reason is None
    jpg = next(r for r in cat.formats if r.format == "jpg")
    assert jpg.aliases == ["jpeg", "jpe"]
    assert [c.name for c in cat.converters] == ["img", "vid"]
    assert cat.converters[0].categories == ["image"]


@pytest.mark.usefixtures("isolated_registry")
def test_catalog_rows_sorted_by_category_then_name(make_converter):
    registry.register(make_converter("mix", {"mp3", "png", "bmp", "mp4"}, {"wav"}))
    assert [r.format for r in catalog.catalog().formats] == ["bmp", "png", "mp3", "mp4"]


@pytest.mark.usefixtures("isolated_registry")
def test_catalog_uses_injected_availability(make_converter):
    registry.register(make_converter("img", {"png"}, {"jpg"}))
    cat = catalog.catalog(lambda _cls: "No running worker can do this conversion.")
    target = cat.formats[0].targets[0]
    assert target.available is False
    assert target.reason == "No running worker can do this conversion."


def test_catalog_round_trips_as_json():
    cat = catalog.catalog()
    assert Catalog.model_validate_json(cat.model_dump_json()) == cat


def test_converter_options_image():
    opts = {o.name: o for o in catalog.converter_options("image")}
    q = opts["quality"]
    assert (q.type, q.minimum, q.maximum, q.has_default) == (
        "integer",
        1,
        100,
        False,
    )
    s = opts["strip_metadata"]
    assert (s.type, s.default, s.has_default) == (
        "boolean",
        True,
        True,
    )
    assert s.description.startswith("Remove EXIF")
    assert opts["resize"].type == "text"
    assert list(opts) == ["resize", "strip_metadata", "quality"]


def test_converter_options_carry_the_targets_an_option_is_limited_to():
    opts = {o.name: o for o in catalog.converter_options("image")}
    assert opts["quality"].targets == ["avif", "jpg"]
    assert opts["strip_metadata"].targets is None


@pytest.mark.usefixtures("isolated_registry")
def test_converter_options_choice_and_open_bounds(make_converter):
    fields = {
        "mode": (Literal["a", "b"], "a"),
        "ratio": (Annotated[float, Field(gt=0, lt=1)], 0.5),
    }
    registry.register(make_converter("opt", {"png"}, {"jpg"}, fields=fields))
    opts = {o.name: o for o in catalog.converter_options("opt")}
    assert (opts["mode"].type, opts["mode"].choices, opts["mode"].default) == (
        "choice",
        [ChoiceInfo(value="a", label="A"), ChoiceInfo(value="b", label="B")],
        "a",
    )
    r = opts["ratio"]
    assert (r.type, r.minimum, r.maximum) == ("number", 0, 1)
    assert r.exclusive_minimum
    assert r.exclusive_maximum


def test_converter_options_unknown_suggests():
    with pytest.raises(UnsupportedConversionError) as exc:
        catalog.converter_options("imgae")
    assert exc.value.suggestions == ("image",)


@pytest.mark.parametrize(
    ("text", "via", "formats"),
    [
        ("jpg", "format", ("jpg",)),
        (" JPEG ", "format", ("jpg",)),
        ("tif", "format", ("tiff",)),
        (".jpe", "extension", ("jpg",)),
        (".PNG", "extension", ("png",)),
        ("image/jpeg", "mime", ("jpg",)),
        ("AUDIO/MPEG", "mime", ("mp3",)),
    ],
)
def test_resolve_formats(text, via, formats):
    m = catalog.resolve(text)
    assert (m.via, m.formats) == (via, formats)


def test_resolve_category_and_converter_together():
    m = catalog.resolve("image")
    assert (m.via, m.categories, m.converters) == ("category", ("image",), ("image",))


def test_resolve_category_only():
    m = catalog.resolve("Archive")
    assert (m.via, m.categories, m.converters) == ("category", ("archive",), ())


@pytest.mark.usefixtures("isolated_registry")
def test_resolve_converter_only(make_converter):
    registry.register(make_converter("pillow", {"png"}, {"jpg"}))
    m = catalog.resolve("pillow")
    assert (m.via, m.converters, m.categories) == ("converter", ("pillow",), ())


def test_resolve_typo_suggests():
    m = catalog.resolve("jpgg")
    assert m.via == "none"
    assert m.suggestions[0] == "jpg"


def test_resolve_typo_suggests_categories_and_converters():
    assert "video" in catalog.resolve("vidoe").suggestions


@pytest.mark.parametrize("text", ["", "   ", ".nope", "x/y", "photos/x.png"])
def test_resolve_nothing(text):
    assert catalog.resolve(text).via == "none"


def test_catalog_labels_formats_targets_categories_converters():
    cat = catalog.catalog()
    jpg = next(r for r in cat.formats if r.format == "jpg")
    assert jpg.label == "JPEG"
    assert {t.format: t.label for t in jpg.targets}["png"] == "PNG"
    assert [c.name for c in cat.categories] == list(CATEGORIES)
    assert cat.categories[0].label == "Image"
    image = next(c for c in cat.converters if c.name == "image")
    assert image.label == "Image"


def test_every_catalog_entry_has_a_label():
    cat = catalog.catalog()
    assert all(r.label and all(t.label for t in r.targets) for r in cat.formats)
    assert all(c.label for c in cat.categories)
    assert all(c.label and all(o.label for o in c.options) for c in cat.converters)


@pytest.mark.usefixtures("isolated_registry")
def test_converter_label_defaults_and_override(make_converter):
    plain = make_converter("raw_image", {"png"}, {"jpg"})
    named = make_converter("img", {"png"}, {"gif"})
    named.label = "Raster image"
    registry.register(plain)
    registry.register(named)
    labels = {c.name: c.label for c in catalog.catalog().converters}
    assert labels == {"raw_image": "Raw image", "img": "Raster image"}


def test_option_labels():
    opts = {o.name: o for o in catalog.converter_options("image")}
    assert opts["strip_metadata"].label == "Strip metadata"


@pytest.mark.usefixtures("isolated_registry")
def test_explicit_title_is_the_label(make_converter):
    fields = {"speed": (Annotated[int, Field(title="Encoder speed")], 1)}
    registry.register(make_converter("opt", {"png"}, {"jpg"}, fields=fields))
    (speed,) = catalog.converter_options("opt")
    assert speed.label == "Encoder speed"


@pytest.mark.usefixtures("isolated_registry")
def test_option_choices_carry_labels(make_converter):
    fields = {
        "mode": (Literal["fast", "high_quality"], "fast"),
        "level": (Literal[1, 2], 1),
        "mode2": (
            Annotated[
                Literal["fast", "high_quality"],
                Field(json_schema_extra=choice_labels({"fast": "Quick"})),
            ],
            "fast",
        ),
        "maybe": (Literal["x_ray", "y"] | None, None),
    }
    registry.register(make_converter("opt", {"png"}, {"jpg"}, fields=fields))
    opts = {o.name: o for o in catalog.converter_options("opt")}
    assert opts["mode"].choices == [
        ChoiceInfo(value="fast", label="Fast"),
        ChoiceInfo(value="high_quality", label="High quality"),
    ]
    assert opts["level"].choices == [
        ChoiceInfo(value="1", label="1"),
        ChoiceInfo(value="2", label="2"),
    ]
    assert opts["mode2"].choices == [
        ChoiceInfo(value="fast", label="Quick"),
        ChoiceInfo(value="high_quality", label="High quality"),
    ]
    assert opts["maybe"].choices == [
        ChoiceInfo(value="x_ray", label="X ray"),
        ChoiceInfo(value="y", label="Y"),
    ]


@pytest.mark.usefixtures("isolated_registry")
def test_choice_labels_combine_with_only_for(make_converter):
    extra = {**only_for("jpg"), **choice_labels({"a": "A one"})}
    fields = {"mode": (Annotated[Literal["a", "b"], Field(json_schema_extra=extra)], "a")}
    registry.register(make_converter("opt", {"png"}, {"jpg", "gif"}, fields=fields))
    (mode,) = catalog.converter_options("opt")
    assert mode.targets == ["jpg"]
    assert mode.choices == [ChoiceInfo(value="a", label="A one"), ChoiceInfo(value="b", label="B")]


@pytest.mark.usefixtures("isolated_registry")
def test_choice_labels_reject_unknown_values(make_converter):
    extra = choice_labels({"nope": "X"})
    fields = {"mode": (Annotated[Literal["a", "b"], Field(json_schema_extra=extra)], "a")}
    registry.register(make_converter("opt", {"png"}, {"jpg"}, fields=fields))
    with pytest.raises(ValueError, match="nope"):
        catalog.converter_options("opt")


@pytest.mark.usefixtures("isolated_registry")
def test_choice_labels_inside_an_optional_are_used(make_converter):
    inner = Annotated[Literal["x_ray", "y"], Field(json_schema_extra=choice_labels({"y": "Why"}))]
    fields = {"pick": (inner | None, None)}
    registry.register(make_converter("opt", {"png"}, {"jpg"}, fields=fields))
    (pick,) = catalog.converter_options("opt")
    assert pick.choices == [
        ChoiceInfo(value="x_ray", label="X ray"),
        ChoiceInfo(value="y", label="Why"),
    ]


@pytest.mark.usefixtures("isolated_registry")
def test_choice_labels_inside_an_optional_reject_unknown_values(make_converter):
    inner = Annotated[Literal["a", "b"], Field(json_schema_extra=choice_labels({"nope": "X"}))]
    fields = {"pick": (inner | None, None)}
    registry.register(make_converter("opt", {"png"}, {"jpg"}, fields=fields))
    with pytest.raises(ValueError, match="nope"):
        catalog.converter_options("opt")


def test_filter_catalog_treats_blank_filters_as_not_given():
    cat = catalog.catalog()
    blank = catalog.CatalogFilter(source="", target=" ", group="", converter="\t")
    assert catalog.filter_catalog(cat, blank) == cat


def test_filter_catalog_without_filters_keeps_everything():
    cat = catalog.catalog()
    assert catalog.filter_catalog(cat, catalog.CatalogFilter()) == cat


def test_filter_by_source_takes_aliases_and_case():
    out = catalog.filter_catalog(catalog.catalog(), catalog.CatalogFilter(source=" JPEG "))
    assert [r.format for r in out.formats] == ["jpg"]


def test_filter_by_target_keeps_the_rows_other_targets():
    out = catalog.filter_catalog(catalog.catalog(), catalog.CatalogFilter(target="webp"))
    assert out.formats
    assert all(any(t.format == "webp" for t in r.targets) for r in out.formats)
    png = next(r for r in out.formats if r.format == "png")
    assert any(t.format == "jpg" for t in png.targets)


def test_filter_by_group():
    out = catalog.filter_catalog(catalog.catalog(), catalog.CatalogFilter(group=" Image "))
    assert out.formats
    assert {r.category for r in out.formats} == {"image"}


def test_filter_by_converter_trims_targets_and_converters():
    out = catalog.filter_catalog(catalog.catalog(), catalog.CatalogFilter(converter="webp"))
    assert out.formats
    assert {t.converter for r in out.formats for t in r.targets} == {"webp"}
    assert [c.name for c in out.converters] == ["webp"]


def test_filters_combine_and_may_leave_nothing():
    cat = catalog.catalog()
    png = next(r for r in cat.formats if r.format == "png")
    without_webp = png.model_copy(
        update={"targets": [t for t in png.targets if t.format != "webp"]}
    )
    cat = cat.model_copy(
        update={"formats": [without_webp if r.format == "png" else r for r in cat.formats]}
    )
    out = catalog.filter_catalog(cat, catalog.CatalogFilter(source="png", converter="webp"))
    assert out.formats == []
    assert out.categories == cat.categories


def test_unknown_values_are_all_reported():
    f = catalog.CatalogFilter(source="pgn", group="imgae", converter="imag")
    with pytest.raises(catalog.CatalogFilterError) as raised:
        catalog.filter_catalog(catalog.catalog(), f)
    problems = raised.value.problems
    assert [p.field for p in problems] == ["source", "group", "converter"]
    assert [p.kind for p in problems] == ["format", "category", "converter"]
    assert [p.value for p in problems] == ["pgn", "imgae", "imag"]
    assert "png" in problems[0].suggestions
    assert "image" in problems[1].suggestions
    assert "image" in problems[2].suggestions


@pytest.mark.parametrize("value", [".png", "image/png"])
def test_extensions_and_mime_types_are_not_formats_in_filters(value):
    with pytest.raises(catalog.CatalogFilterError):
        catalog.filter_catalog(catalog.catalog(), catalog.CatalogFilter(source=value))


def test_installable_program(isolated_registry, make_converter, monkeypatch):  # noqa: ARG001
    from convertly_core.framework import requirements

    monkeypatch.setattr(requirements, "locate", lambda _: None)
    ffmpeg = requirements.Program("ffmpeg", managed=True)
    other = requirements.Program("pandoc")
    only = registry.register(make_converter("a", {"png"}, {"mp4"}, requires=(ffmpeg,)))
    both = registry.register(make_converter("b", {"png"}, {"gif"}, requires=(ffmpeg, other)))
    ready = registry.register(make_converter("c", {"png"}, {"jpg"}))
    assert [catalog.installable(cls) for cls in (only, both, ready)] == [ffmpeg, None, None]
    found = {t.format: t.installable for t in catalog.targets_for("png")}
    assert found == {"jpg": None, "gif": None, "mp4": "ffmpeg"}


def test_many_pairs_look_for_the_program_once(isolated_registry, make_converter, monkeypatch):  # noqa: ARG001
    """Looking through PATH is slow, and the completion catalog asks about every pair."""
    from convertly_core.framework import requirements

    looked = []
    monkeypatch.setattr(requirements, "locate", looked.append)  # returns None: not found
    ffmpeg = requirements.Program("ffmpeg", managed=True)
    sources = {"mp4", "mkv", "webm", "avi"}
    registry.register(make_converter("a", sources, {"gif", "webp", "mp3"}, requires=(ffmpeg,)))
    for source in sources:
        assert all(t.installable == "ffmpeg" for t in catalog.targets_for(source))
    assert len(looked) <= 2  # why it is missing, and whether it can be installed


def test_a_broken_setting_is_not_installable(
    isolated_registry,  # noqa: ARG001
    make_converter,
    use_core_settings,
    tmp_path,
):
    from convertly_core.core_settings import CoreSettings
    from convertly_core.framework.requirements import Program

    use_core_settings(CoreSettings(ffmpeg_path=tmp_path / "gone"))
    cls = make_converter("a", {"png"}, {"mp4"}, requires=(Program("ffmpeg", managed=True),))
    assert catalog.installable(cls) is None
