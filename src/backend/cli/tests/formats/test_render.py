import io

from rich.console import Console

from convertly_cli.common.output import Mode
from convertly_cli.formats.render import (
    render_missing,
    render_options,
    render_rows,
    shown_targets,
)
from convertly_core.framework.catalog import (
    Catalog,
    ConverterInfo,
    FormatRow,
    TargetInfo,
    catalog,
)


def text(renderable):
    buf = io.StringIO()
    Console(file=buf, width=80, no_color=True, highlight=False, legacy_windows=False).print(
        renderable
    )
    return buf.getvalue()


def row(fmt, targets, category="image", reason="Pillow not installed"):
    return FormatRow(
        format=fmt,
        label=fmt.upper(),
        category=category,
        aliases=[],
        extensions=[f".{fmt}"],
        mime="x/y",
        targets=[
            TargetInfo(
                format=t, label=t.upper(), converter="c", available=a, reason=None if a else reason
            )
            for t, a in targets
        ],
    )


def test_table_hides_same_format_and_notes_it():
    r = row("jpg", [("png", True), ("jpg", True)])
    assert shown_targets(r) == ["png"]
    assert "re-encode" in text(render_rows([r], Mode.PLAIN, categories={}))


def test_unavailable_target_is_starred_with_footnote():
    out = text(
        render_rows([row("png", [("gif", True), ("mp4", False)])], Mode.PLAIN, categories={})
    )
    assert "mp4*" in out
    assert "run `convertly formats --all` for install hints" in out


def test_fully_unavailable_row_shows_reason():
    out = text(render_rows([row("mp4", [("webm", False)], "video")], Mode.PLAIN, categories={}))
    assert "(Pillow not installed)" in out


def test_no_footnote_when_all_available():
    assert "*" not in text(render_rows([row("png", [("gif", True)])], Mode.PLAIN, categories={}))


def test_table_has_headers_and_group():
    out = text(render_rows([row("png", [("gif", True)])], Mode.PLAIN, categories={}))
    assert "From" in out
    assert "To" in out
    assert "Group" in out
    assert "image" in out


def test_table_never_truncates_targets():
    many = [(f"t{i:02d}", True) for i in range(40)]
    out = text(render_rows([row("png", many)], Mode.PLAIN, categories={}))
    assert all(f"t{i:02d}" in out for i in range(40))
    assert "…" not in out


def test_options_table_columns():
    image = next(c for c in catalog().converters if c.name == "image")
    out = text(render_options(image, Mode.PLAIN))
    for s in ("Image options", "--quality", "integer", "1-100", "Remove EXIF"):
        assert s in out
    assert "--strip-metadata/--no-strip-metadata" in out


def test_options_table_without_options():
    plain = ConverterInfo(name="plain", label="Plain", categories=[], options=[])
    assert "Plain has no options." in text(render_options(plain, Mode.PLAIN))


def test_missing_lists_each_reason_once():
    cat = Catalog(
        categories=[],
        formats=[row("png", [("gif", False)]), row("bmp", [("tiff", False)])],
        converters=[],
    )
    out = text(render_missing(cat, Mode.PLAIN))
    assert "Missing tools" in out
    assert out.count("Pillow not installed") == 1


def test_bracketed_reason_is_printed_as_is():
    hint = "Pillow not installed (install convertly-core[image])"
    out = text(render_rows([row("png", [("gif", False)], reason=hint)], Mode.PLAIN, categories={}))
    assert "convertly-core[image]" in out


def test_bracketed_description_is_printed_as_is():
    from convertly_core.framework.catalog_schemas import OptionInfo

    opt = OptionInfo(
        name="x",
        label="X",
        type="text",
        default="[b]",
        has_default=True,
        minimum=None,
        maximum=None,
        exclusive_minimum=False,
        exclusive_maximum=False,
        choices=None,
        description="Use [red] or [b]x[/b] here",
    )
    out = text(
        render_options(ConverterInfo(name="c", label="C", categories=[], options=[opt]), Mode.PLAIN)
    )
    assert "Use [red] or [b]x[/b] here" in out
    assert "[b]" in out


def test_rich_rows_are_panels_per_category():
    rows = [row("png", [("gif", True)]), row("mp4", [("webm", False)], "video")]
    out = text(render_rows(rows, Mode.RICH, categories={}))
    assert "╭─ Image" in out
    assert "╭─ Video" in out
    assert "png  →  gif" in out
    assert "webm*" in out
    assert "Group" not in out


def test_rich_options_look_like_help():
    image = next(c for c in catalog().converters if c.name == "image")
    out = text(render_options(image, Mode.RICH))
    assert "╭─ Image options" in out
    assert "INTEGER RANGE [1<=x<=100]" in out
    assert "[default:" in out


def test_rich_missing_is_a_panel():
    cat = Catalog(categories=[], formats=[row("png", [("gif", False)])], converters=[])
    assert "╭─ Missing tools" in text(render_missing(cat, Mode.RICH))


def test_plain_has_no_panels():
    out = text(render_rows([row("png", [("gif", True)])], Mode.PLAIN, categories={}))
    assert "╭" not in out


def test_rich_panels_use_category_labels():
    out = text(
        render_rows([row("png", [("gif", True)])], Mode.RICH, categories={"image": "Pictures"})
    )
    assert "╭─ Pictures" in out


def test_plain_group_column_keeps_the_category_key():
    out = text(
        render_rows([row("png", [("gif", True)])], Mode.PLAIN, categories={"image": "Pictures"})
    )
    assert "image" in out
    assert "Pictures" not in out


def test_options_title_uses_converter_label():
    from convertly_core.framework.catalog_schemas import OptionInfo

    opt = OptionInfo(
        name="x",
        label="X",
        type="boolean",
        default=True,
        has_default=True,
        minimum=None,
        maximum=None,
        exclusive_minimum=False,
        exclusive_maximum=False,
        choices=None,
        description="Something.",
    )
    conv = ConverterInfo(name="img", label="Raster image", categories=[], options=[opt])
    assert "Raster image options" in text(render_options(conv, Mode.PLAIN))


def test_no_options_message_uses_converter_label():
    conv = ConverterInfo(name="img", label="Raster image", categories=[], options=[])
    assert "Raster image has no options." in text(render_options(conv, Mode.PLAIN))
