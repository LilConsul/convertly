from typing import Literal

import click
import rich_click
from click.testing import CliRunner

from convertly_cli.convert.command import convert
from convertly_cli.convert.options import converter_options, takes_value, user_set
from convertly_core.framework import registry


def test_image_options_types():
    opts = {o.name: o for o in converter_options(registry.find("png", "jpg"))}
    assert isinstance(opts["quality"].type, click.IntRange)
    assert (opts["quality"].type.min, opts["quality"].type.max) == (1, 100)
    assert opts["strip_metadata"].is_bool_flag
    assert "--no-strip-metadata" in opts["strip_metadata"].secondary_opts
    assert opts["resize"].type is click.STRING
    assert opts["quality"].show_default is False  # MISSING default


def _flag_names(cls) -> set[str]:
    """Every long flag a converter defines, including --no-x secondaries, without dashes."""
    return {
        n.removeprefix("--") for o in converter_options(cls) for n in (*o.opts, *o.secondary_opts)
    }


def _convert_flags() -> set[str]:
    """The long flags `convert` defines itself, plus --help, without dashes.

    Read from the command, so a flag added to `convert` is guarded without updating a list.
    """
    names = {n for p in convert.params for n in (*p.opts, *p.secondary_opts) if n.startswith("--")}
    return {n.removeprefix("--") for n in names} | {"help"}


def test_convert_flags_are_read_from_the_command():
    assert {"to", "output-dir", "json", "no-color", "dry-run", "help"} <= _convert_flags()


def test_no_converter_option_clashes_with_convert_flags():
    for cls in registry.classes():
        assert not _flag_names(cls) & _convert_flags(), cls.name


def test_clash_check_catches_no_prefixed_secondary(make_converter):
    cls = make_converter("c", {"png"}, {"jpg"}, fields={"color": (bool, True)})
    assert _flag_names(cls) & _convert_flags() == {"no-color"}


def test_unbounded_numbers_are_typed(make_converter):
    cls = make_converter("n", {"png"}, {"jpg"}, fields={"count": (int, 1), "ratio": (float, 0.5)})
    opts = {o.name: o for o in converter_options(cls)}
    assert opts["count"].type is click.INT
    assert opts["ratio"].type is click.FLOAT


def test_one_kind_per_option_name():
    kinds: dict[str, bool] = {}
    for cls in registry.classes():
        for o in converter_options(cls):
            assert kinds.setdefault(o.name, o.is_flag) == o.is_flag, o.name


def test_takes_value():
    assert takes_value("--quality") is True
    assert takes_value("--no-strip-metadata") is False
    assert takes_value("--nonsense") is None


def test_literal_becomes_choice(make_converter):
    cls = make_converter("m", {"png"}, {"jpg"}, fields={"mode": (Literal["fast", "small"], "fast")})
    (opt,) = converter_options(cls)
    assert isinstance(opt.type, click.Choice)
    assert list(opt.type.choices) == ["fast", "small"]


def test_user_set_returns_only_command_line_values(make_converter):
    cls = make_converter(
        "m",
        {"png"},
        {"jpg"},
        fields={"mode": (Literal["fast", "small"], "fast"), "flag": (bool, True)},
    )
    seen: dict[str, object] = {}

    @click.command(params=converter_options(cls))
    @click.pass_context
    def cmd(ctx, **_params):
        seen.update(user_set(ctx, cls))

    result = CliRunner().invoke(cmd, ["--mode", "small"])
    assert result.exit_code == 0, result.output
    assert seen == {"mode": "small"}


def test_option_info_agrees_with_click_options():
    import click

    from convertly_cli.formats.render import option_flag
    from convertly_core.framework import catalog

    for cls in registry.classes():
        info = {o.name: o for o in catalog.converter_options(cls.name)}
        for opt in converter_options(cls):
            o = info[opt.name]
            assert option_flag(o) == "/".join([*opt.opts, *opt.secondary_opts])
            assert (o.type == "boolean") == opt.is_flag
            if isinstance(opt.type, click.IntRange | click.FloatRange):
                assert (o.minimum, o.maximum) == (opt.type.min, opt.type.max)
            if isinstance(opt.type, click.Choice):
                assert [c.value for c in o.choices or []] == list(opt.type.choices)


def _panels(cls):
    panels = set()
    for o in converter_options(cls):
        assert isinstance(o, rich_click.RichOption)
        panels.add(o.panel)
    return panels


def test_help_panel_is_titled_with_the_converter_label(make_converter):
    named = make_converter("img", {"png"}, {"jpg"}, fields={"tables": (bool, True)})
    named.label = "Raster image"
    plain = make_converter("raw_image", {"png"}, {"jpg"}, fields={"tables": (bool, True)})
    assert _panels(named) == {"Raster image options"}
    assert _panels(plain) == {"Raw image options"}
