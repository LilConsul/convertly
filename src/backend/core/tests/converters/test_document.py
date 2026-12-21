import base64
from zipfile import ZipFile

import pytest

from convertly_core import convert
from convertly_core.converters.document import PANDOC
from convertly_core.formats import detect_format


@pytest.fixture
def pandoc() -> None:
    if (reason := PANDOC.missing_reason()) is not None:
        pytest.skip(reason)


@pytest.mark.integration
@pytest.mark.usefixtures("pandoc")
@pytest.mark.parametrize("route", [("html", "docx", "epub"), ("epub", "docx", "html")])
def test_document_round_trip(tmp_path, route):
    src = tmp_path / "input.md"
    src.write_text("# A sample\n\nText with **emphasis**.\n", encoding="utf-8")
    for step, target in enumerate((*route, "md")):
        source = detect_format(src)
        result = convert(src, target, out_dir=tmp_path / str(step))
        src = result.output
        assert detect_format(src) == target
        assert result.converter == (
            "html_markdown" if (source, target) == ("html", "md") else "pandoc"
        )
    assert "**emphasis**" in src.read_text(encoding="utf-8")


@pytest.mark.integration
@pytest.mark.usefixtures("pandoc")
@pytest.mark.parametrize("container", ["docx", "epub"])
def test_embedded_images_are_bundled(tmp_path, make_image, container):
    png = make_image()
    data = base64.b64encode(png.read_bytes()).decode("ascii")
    src = tmp_path / "picture.md"
    src.write_text(f"![A sample](data:image/png;base64,{data})\n", encoding="utf-8")
    doc = convert(src, container).output

    result = convert(doc, "md")
    assert result.output.suffix == ".zip"
    with ZipFile(result.output) as archive:
        assert archive.namelist() == result.files
        markdown = archive.read("picture.md").decode()
        (media,) = [name for name in archive.namelist() if name.startswith("media/")]
        assert media in markdown
        assert archive.read(media) == png.read_bytes()

    result = convert(doc, "md", {"extract_media": False}, out_dir=tmp_path / "single")
    assert result.output.suffix == ".md"
    assert not result.files


@pytest.mark.integration
@pytest.mark.usefixtures("pandoc")
def test_html_options(tmp_path):
    src = tmp_path / "input.md"
    src.write_text("# Heading\n\n~~removed~~\n", encoding="utf-8")
    result = convert(src, "html", {"toc": True})
    html = result.output.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in html
    assert 'href="#heading"' in html
    assert "<del>removed</del>" in html

    result = convert(
        src, "html", {"standalone": False, "markdown_flavor": "commonmark"}, overwrite=True
    )
    html = result.output.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" not in html
    assert "~~removed~~" in html


@pytest.mark.integration
@pytest.mark.usefixtures("pandoc")
def test_plain_text_input_is_literal(tmp_path):
    src = tmp_path / "input.txt"
    src.write_text("# Heading\n<script>\n", encoding="utf-8")
    result = convert(src, "html", {"standalone": False})
    html = result.output.read_text(encoding="utf-8")
    assert "<p># Heading</p>" in html
    assert "<p>&lt;script&gt;</p>" in html


@pytest.fixture
def html_report(tmp_path):
    src = tmp_path / "report.html"
    src.write_text(
        "<!DOCTYPE html><html><body><h1>Sales</h1><p>Weekly report</p>"
        "<table><tr><th>Fruit</th></tr><tr><td>Apple</td></tr></table>"
        "<table><tr><th>Fruit</th></tr><tr><td>Pear</td></tr></table></body></html>",
        encoding="utf-8",
    )
    return src


@pytest.mark.integration
@pytest.mark.usefixtures("pandoc")
def test_html_document_by_default(html_report):
    text = convert(html_report, "md").output.read_text(encoding="utf-8")
    assert all(word in text for word in ("Sales", "Weekly report", "Apple", "Pear"))


@pytest.mark.parametrize("options", [{"table": "second"}, {"header": False}])
def test_html_data_options_keep_the_first_table(html_report, options):
    from convertly_core.engine.conversion import validate_conversion

    checked = validate_conversion("html", "md", options, check_requirements=False)
    text = convert(html_report, "md", checked.submitted_options).output.read_text(encoding="utf-8")
    assert "Apple" in text
    assert "Sales" not in text
    assert "Pear" not in text
    assert ("column_1" if "header" in options else "Fruit") in text


def test_html_without_pandoc(html_report, monkeypatch):
    from convertly_core.framework import requirements

    monkeypatch.setattr(requirements, "locate", lambda _: None)
    requirements.clear_cache()
    text = convert(html_report, "md").output.read_text(encoding="utf-8")
    assert "Apple" in text
    assert "Pear" not in text
