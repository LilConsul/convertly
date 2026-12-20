import os
from pathlib import Path
from typing import override

import pytest
from pydantic import Field

from convertly_core.engine.batch import BatchInput, Failed, Skipped, plan_batch
from convertly_core.errors import InvalidOptionsError, SkipCode, UnsupportedConversionError
from convertly_core.framework import registry
from convertly_core.framework.requirements import Requirement


@pytest.fixture(autouse=True)
def converters(isolated_registry, make_converter):  # noqa: ARG001 - registers into it
    registry.register(
        make_converter(
            "img", {"png", "jpg"}, {"webp"}, fields={"quality": (int, Field(80, le=100))}
        )
    )
    registry.register(make_converter("gif2webp", {"gif"}, {"webp"}))


def batch(*paths: Path) -> list[BatchInput]:
    return [BatchInput(p, None) for p in paths]


def test_mixed_batch_skips_and_converts(tmp_path, make_image):
    pdf = tmp_path / "notes.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    thumbs = tmp_path / "Thumbs.junk"
    thumbs.write_bytes(b"\x00\x01junk")
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"\x89PNG garbage")
    inputs = batch(
        make_image("a.png"), make_image("b.jpg"), pdf, make_image("c.webp"), thumbs, broken
    )

    plan = plan_batch(inputs, "webp", {"img": {"quality": 70}})

    by = {i.src.name: i for i in plan.items}
    assert plan.target == "webp"
    assert by["a.png"].outcome is None
    assert by["a.png"].options == {"quality": 70}
    assert by["a.png"].output == tmp_path / "a.webp"
    assert by["a.png"].converter == "img"
    assert by["a.png"].input_size == (tmp_path / "a.png").stat().st_size
    assert by["notes.pdf"].outcome == Skipped(SkipCode.UNSUPPORTED, "pdf -> webp is not supported")
    assert by["c.webp"].outcome == Skipped(SkipCode.SAME_FORMAT, "already webp")
    assert by["Thumbs.junk"].outcome is not None
    assert by["Thumbs.junk"].outcome.code == "unknown_format"
    assert isinstance(by["broken.png"].outcome, Failed)
    assert by["broken.png"].outcome.code == "invalid_input"
    assert [i.src.name for i in plan.items] == sorted(i.src.name for i in plan.items)
    assert [plan.items[i].src.name for i in plan.todo] == ["a.png", "b.jpg"]


def test_empty_file_with_registered_extension_fails(tmp_path):
    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")
    (item,) = plan_batch(batch(empty), "webp", {}).items
    assert item.outcome is not None
    assert (type(item.outcome), item.outcome.code) == (Failed, "invalid_input")


def test_too_large_fails(make_image, use_core_settings):
    from convertly_core.core_settings import CoreSettings

    use_core_settings(CoreSettings(_env_file=None, max_input_size=10))
    (item,) = plan_batch(batch(make_image("a.png")), "webp", {}).items
    assert item.outcome is not None
    assert (type(item.outcome), item.outcome.code) == (Failed, "input_too_large")


def test_option_dropped_where_converter_lacks_it(make_image):
    plan = plan_batch(
        batch(make_image("a.png"), make_image("icon.gif")), "webp", {"img": {"quality": 70}}
    )
    by = {i.src.name: i for i in plan.items}
    assert by["icon.gif"].outcome is None
    assert by["icon.gif"].dropped == ("quality",)
    assert by["icon.gif"].options == {}
    assert by["a.png"].dropped == ()


def test_default_options_are_listed(make_image):
    (item,) = plan_batch(batch(make_image("a.png")), "webp", {}).items
    assert item.options == {"quality": 80}


def test_value_rejected_by_every_converter_raises(make_image):
    with pytest.raises(InvalidOptionsError) as exc:
        plan_batch(
            batch(make_image("a.png"), make_image("icon.gif")), "webp", {"img": {"quality": 400}}
        )
    assert exc.value.errors[0]["loc"] == ("quality",)


def test_value_rejected_by_one_converter_is_dropped_there(make_converter, make_image):
    registry.register(
        make_converter("bmp2webp", {"bmp"}, {"webp"}, fields={"quality": (int, Field(80, le=500))})
    )
    plan = plan_batch(
        batch(make_image("a.png"), make_image("b.bmp")),
        "webp",
        {"img": {"quality": 400}, "bmp2webp": {"quality": 400}},
    )
    by = {i.src.name: i for i in plan.items}
    assert by["a.png"].options == {"quality": 80}
    assert by["a.png"].dropped == ("quality",)
    assert by["b.bmp"].options == {"quality": 400}
    assert by["b.bmp"].dropped == ()


def test_clash_numbered_in_sorted_order(tmp_path, make_image):
    plan = plan_batch(batch(make_image("a.png"), make_image("a.jpg")), "webp", {})
    first, second = plan.items
    assert (first.src.name, first.output, first.renamed_from) == (
        "a.jpg",
        tmp_path / "a.webp",
        None,
    )
    assert (second.src.name, second.output) == ("a.png", tmp_path / "a-1.webp")
    assert second.renamed_from == tmp_path / "a.webp"


def test_clash_is_case_insensitive(tmp_path, make_image):
    plan = plan_batch(batch(make_image("A.png"), make_image("a.jpg")), "webp", {})
    assert [i.output for i in plan.items] == [tmp_path / "A.webp", tmp_path / "a-1.webp"]


def test_numbering_skips_names_taken_in_batch(tmp_path, make_image):
    plan = plan_batch(
        batch(make_image("a.png"), make_image("a.jpg"), make_image("a-1.gif")), "webp", {}
    )
    by = {i.src.name: i.output for i in plan.items}
    assert by == {
        "a-1.gif": tmp_path / "a-1.webp",
        "a.jpg": tmp_path / "a.webp",
        "a.png": tmp_path / "a-2.webp",
    }


def test_numbering_ignores_files_on_disk(tmp_path, make_image):
    (tmp_path / "a.webp").write_bytes(b"old")
    (item,) = plan_batch(batch(make_image("a.png")), "webp", {}).items
    assert item.output == tmp_path / "a.webp"
    assert item.outcome is not None
    assert (type(item.outcome), item.outcome.code) == (Failed, "output_exists")


@pytest.mark.parametrize(("policy", "expected"), [("skip", "exists"), ("update", "up_to_date")])
def test_existing_policies(tmp_path, make_image, policy, expected):
    src = make_image("a.png")
    out = tmp_path / "a.webp"
    out.write_bytes(b"old")
    os.utime(src, (1_000, 1_000))
    os.utime(out, (2_000, 2_000))
    (item,) = plan_batch(batch(src), "webp", {}, existing=policy).items
    assert item.outcome is not None
    assert (type(item.outcome), item.outcome.code) == (Skipped, expected)
    assert item.output == out


def test_update_replaces_older_output(tmp_path, make_image):
    src = make_image("a.png")
    out = tmp_path / "a.webp"
    out.write_bytes(b"old")
    os.utime(out, (1_000, 1_000))
    os.utime(src, (2_000, 2_000))
    (item,) = plan_batch(batch(src), "webp", {}, existing="update").items
    assert item.outcome is None
    assert item.replace


def test_overwrite_replaces(tmp_path, make_image):
    (tmp_path / "a.webp").write_bytes(b"old")
    (item,) = plan_batch(batch(make_image("a.png")), "webp", {}, existing="overwrite").items
    assert (item.outcome, item.replace) == (None, True)


def test_new_output_does_not_replace(make_image):
    (item,) = plan_batch(batch(make_image("a.png")), "webp", {}, existing="overwrite").items
    assert (item.outcome, item.replace) == (None, False)


def test_relative_structure_under_out_dir(tmp_path, make_image):
    src = make_image("a.png")
    out = tmp_path / "out"
    plan = plan_batch(
        [BatchInput(src, Path("old")), BatchInput(make_image("b.png"), None)],
        "webp",
        {},
        out_dir=out,
    )
    assert [i.output for i in plan.items] == [out / "old" / "a.webp", out / "b.webp"]


def test_name_template_and_n(tmp_path, make_image):
    plan = plan_batch(
        batch(make_image("b.png"), make_image("a.png")), "webp", {}, name="{n}-{stem}.{ext}"
    )
    assert [i.output for i in plan.items] == [tmp_path / "1-a.webp", tmp_path / "2-b.webp"]


def test_bad_name_template_raises(make_image):
    with pytest.raises(InvalidOptionsError):
        plan_batch(batch(make_image("a.png")), "webp", {}, name="{nope}")


class _Missing(Requirement):
    @override
    def missing_reason(self) -> str | None:
        return "magick not found (install ImageMagick)"

    label = "magick"
    kind = "program"

    @override
    def install_hint(self) -> str:
        return "install ImageMagick"


def test_missing_tool_fails_items(make_converter, make_image):
    registry.register(make_converter("bmp2webp", {"bmp"}, {"webp"}, requires=[_Missing()]))
    (item,) = plan_batch(batch(make_image("a.bmp")), "webp", {}).items
    assert item.outcome == Failed(
        "missing_tool", "bmp2webp: magick not found (install ImageMagick)"
    )
    assert item.converter == "bmp2webp"


def test_unknown_target_raises(make_image):
    with pytest.raises(UnsupportedConversionError):
        plan_batch(batch(make_image("a.png")), "nope", {})


def test_target_alias_is_normalized(make_image):
    plan = plan_batch(batch(make_image("a.png")), "WEBP", {})
    assert plan.target == "webp"
    assert plan.todo == (0,)


def test_clash_between_relative_and_absolute_paths(tmp_path, make_image, monkeypatch):
    monkeypatch.chdir(tmp_path)
    make_image("a.jpg")
    plan = plan_batch(batch(make_image("A.png"), Path("a.jpg")), "webp", {})
    assert [i.output for i in plan.items] == [tmp_path / "A.webp", Path("a-1.webp")]


@pytest.mark.parametrize("existing", ["fail", "overwrite", "skip", "update"])
def test_output_never_lands_on_its_input(tmp_path, make_image, existing):
    src = make_image("a.png")
    (item,) = plan_batch(batch(src), "webp", {}, name="{stem}.png", existing=existing).items
    assert (item.output, item.renamed_from) == (tmp_path / "a-1.png", src)
    assert (item.outcome, item.replace) == (None, False)


def test_output_never_lands_on_another_input(tmp_path, make_image):
    inputs = batch(make_image("1.png"), make_image("2.jpg"), make_image("2.png"))
    plan = plan_batch(inputs, "webp", {}, name="{n}.png", existing="overwrite")
    assert [(i.src.name, i.output) for i in plan.items] == [
        ("1.png", tmp_path / "1-1.png"),
        ("2.jpg", tmp_path / "2-1.png"),
        ("2.png", tmp_path / "3.png"),
    ]
    assert not any(i.replace for i in plan.items)


def test_skipped_input_is_not_an_output(tmp_path, make_image):
    plan = plan_batch(batch(make_image("a.png"), make_image("a.webp")), "webp", {})
    by = {i.src.name: i for i in plan.items}
    assert by["a.png"].output == tmp_path / "a-1.webp"
    assert by["a.png"].outcome is None


@pytest.fixture
def reencoder(make_converter):
    registry.register(make_converter("re", {"png", "jpg"}, {"png"}))


@pytest.mark.usefixtures("reencoder")
def test_in_place_keeps_same_format_items(make_image):
    src = make_image("a.png")
    (item,) = plan_batch(batch(src), "png", {}, in_place=True).items
    assert (item.outcome, item.output, item.in_place) == (None, src, True)
    (kept,) = plan_batch(batch(src), "png", {}).items
    assert kept.outcome == Skipped(SkipCode.SAME_FORMAT, "already png")
    assert kept.in_place is False


def test_in_place_other_format_goes_next_to_input(tmp_path, make_image):
    plan = plan_batch(batch(make_image("a.png")), "webp", {}, in_place=True)
    (item,) = plan.items
    assert (item.outcome, item.output, item.in_place) == (None, tmp_path / "a.webp", True)
    assert plan.in_place is True


@pytest.mark.usefixtures("reencoder")
def test_in_place_numbers_around_other_inputs(tmp_path, make_image):
    plan = plan_batch(batch(make_image("a.jpg"), make_image("a.png")), "png", {}, in_place=True)
    by = {i.src.name: i for i in plan.items}
    assert (by["a.png"].output, by["a.png"].renamed_from) == (tmp_path / "a.png", None)
    assert (by["a.jpg"].output, by["a.jpg"].renamed_from) == (
        tmp_path / "a-1.png",
        tmp_path / "a.png",
    )


@pytest.mark.usefixtures("reencoder")
def test_in_place_existing_policy_ignores_own_input(make_image):
    (item,) = plan_batch(batch(make_image("a.png")), "png", {}, in_place=True).items
    assert (item.outcome, item.replace) == (None, False)


@pytest.mark.parametrize(("existing", "code"), [("skip", "exists"), ("fail", "output_exists")])
def test_in_place_existing_output_of_other_format_follows_policy(make_image, existing, code):
    (webp := make_image("a.png").parent / "a.webp").write_bytes(b"old")
    (item,) = plan_batch(
        batch(webp.with_suffix(".png")), "webp", {}, in_place=True, existing=existing
    ).items
    assert item.outcome is not None
    assert item.outcome.code == code
