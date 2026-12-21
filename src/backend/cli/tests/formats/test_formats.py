import json

import pytest

from cli.tests.conftest import run, run_main
from convertly_core.framework import registry
from convertly_core.framework.catalog import catalog
from convertly_core.framework.catalog_schemas import Catalog
from convertly_core.framework.requirements import Module


def test_formats_uses_rich_click():
    import rich_click

    from convertly_cli.formats.command import formats

    assert isinstance(formats, rich_click.RichCommand)


def test_bare_formats_table():
    r = run("formats")
    assert r.exit_code == 0
    assert "From" in r.stdout
    assert "image" in r.stdout
    assert "png -> jpg" not in r.stdout


def test_query_file(png):
    r = run("formats", png)
    assert r.exit_code == 0
    assert r.stdout.startswith("photo.png: png (image)")


def test_query_format_lists_sources():
    r = run("formats", "jpeg")
    assert r.exit_code == 0
    assert "These convert to jpg:" in r.stdout
    assert "png" in r.stdout


def test_query_category_shows_rows_and_options_once():
    r = run("formats", "image")
    assert r.exit_code == 0
    assert r.stdout.count("Image options") == 1
    assert "--quality" in r.stdout


def test_query_extension_and_mime():
    assert ".jpe is jpg (image)" in run("formats", ".jpe").stdout
    r = run("formats", "image/png")
    assert r.exit_code == 0
    assert "image/png is png (image)" in r.stdout


def test_query_known_category_without_rows():
    r = run("formats", "archive")
    assert (r.exit_code, r.stdout.strip()) == (0, "No conversions from archive files yet.")


def test_query_typo():
    r = run_main("formats", "jpgg")
    assert r.exit_code == 2
    assert "no format, category or converter named 'jpgg'" in r.stderr
    assert "jpg" in r.stderr


def test_query_path_that_does_not_exist_is_no_match(tmp_path):
    r = run_main("formats", tmp_path / "missing.png")
    assert r.exit_code == 2
    assert "Traceback" not in r.stderr
    assert "missing.png" in r.stderr


def test_empty_query_is_usage_error():
    assert run_main("formats", "").exit_code == 2


def test_empty_file_is_input_error(tmp_path):
    (tmp_path / "e.png").write_bytes(b"")
    r = run_main("formats", tmp_path / "e.png")
    assert r.exit_code == 3
    assert "is empty" in r.stderr


def test_flags_and():
    r = run("formats", "--group", "IMAGE", "--to", "gif")
    assert r.exit_code == 0
    assert "gif" in r.stdout


def test_flag_converter_shows_options():
    r = run("formats", "--converter", "image")
    assert r.exit_code == 0
    assert "Image options" in r.stdout


def test_flag_from_without_rows(isolated_registry):  # noqa: ARG001 - start with an empty registry
    assert run("formats", "--from", "pdf").stdout.strip() == "No conversions from pdf yet."


def test_flag_unknown_value():
    r = run_main("formats", "--from", "jpgg", "--json")
    body = json.loads(r.stdout)
    assert r.exit_code == 2
    assert body["error"]["code"] == "usage"
    assert body["error"]["suggestions"][0] == "jpg"


def test_flags_report_the_first_bad_flag_only():
    r = run_main("formats", "--from", "pgn", "--group", "imgae")
    assert r.exit_code == 2
    assert "--from: unknown format 'pgn'" in r.stderr
    assert "--group" not in r.stderr


def test_flag_wrong_kind():
    assert run_main("formats", "--group", "jpg").exit_code == 2


def test_query_with_filter_flag_conflicts():
    assert run_main("formats", "jpg", "--group", "image").exit_code == 2


def test_json_bare_is_the_catalog():
    body = json.loads(run("formats", "--json").stdout)
    assert body["query"] is None
    assert (
        Catalog.model_validate({k: body[k] for k in ("categories", "formats", "converters")})
        == catalog()
    )


def test_json_lists_every_category_with_its_label():
    body = json.loads(run("formats", "jpg", "--json").stdout)
    assert body["categories"][0] == {"name": "image", "label": "Image"}
    assert [c["name"] for c in body["categories"]] == [c.name for c in catalog().categories]


def test_json_query_keeps_same_format_targets():
    body = json.loads(run("formats", "jpg", "--json").stdout)
    assert body["query"] == {"text": "jpg", "via": "format", "suggestions": []}
    assert "jpg" in [t["format"] for t in body["formats"][0]["targets"]]


def test_all_adds_missing_tools(monkeypatch):
    monkeypatch.setattr(registry.find("png", "jpg"), "requires", (Module("nope_mod", extra="x"),))
    r = run("formats", "--all")
    assert "Missing tools" in r.stdout
    assert "nope_mod not installed" in r.stdout
    plain = run("formats").stdout
    assert "*" in plain
    assert "Missing tools" not in plain


def test_plain_output_has_no_escapes():
    assert "\x1b[" not in run("formats", "image").stdout


def test_unreadable_file_is_input_error(png, monkeypatch):
    from convertly_cli.formats import select

    def locked(_path):
        raise PermissionError("locked")

    monkeypatch.setattr(select, "detect_format", locked)
    r = run_main("formats", png)
    assert r.exit_code == 3
    assert "Traceback" not in r.stderr
    assert "photo.png" in r.stderr


@pytest.mark.usefixtures("isolated_registry")
def test_all_formats_explains_missing_pandoc(monkeypatch):
    from convertly_core.converters.document import PandocConverter
    from convertly_core.framework import programs

    registry.register(PandocConverter)
    monkeypatch.setattr(programs, "_on_path", lambda _name: None)
    result = run("formats", "--all", "--converter", "pandoc")
    assert result.exit_code == 0
    assert "pandoc not found on PATH (install: convertly install pandoc)" in result.stdout
