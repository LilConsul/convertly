import pytest

from convertly_core import (
    InvalidInputError,
    InvalidOptionsError,
    PasswordRequired,
    WrongPassword,
    convert,
)
from convertly_core.framework import FidelityReport, StructureCount

pikepdf = pytest.importorskip("pikepdf")
pytest.importorskip("pdfplumber")


def show(x, y, size, text):
    text = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return f"BT /F1 {size} Tf {x} {y} Td ({text}) Tj ET\n"


def ruled_table(cells, left=50, top=600, width=150, height=20):
    xs = [left + width * c for c in range(len(cells[0]) + 1)]
    ys = [top - height * r for r in range(len(cells) + 1)]
    lines = "".join(f"{x} {ys[-1]} m {x} {ys[0]} l S\n" for x in xs)
    lines += "".join(f"{xs[0]} {y} m {xs[-1]} {y} l S\n" for y in ys)
    for r, row in enumerate(cells):
        for c, cell in enumerate(row):
            lines += show(xs[c] + 5, ys[r] - 15, 10, cell)
    return lines


def make_pdf(path, pages, *, encryption=None, image=False):
    """A PDF whose pages run the given content streams, with Helvetica as /F1."""
    with pikepdf.new() as pdf:
        font = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Font,
                Subtype=pikepdf.Name.Type1,
                BaseFont=pikepdf.Name.Helvetica,
                Encoding=pikepdf.Name.WinAnsiEncoding,
            )
        )
        for content in pages:
            page = pdf.add_blank_page(page_size=(595, 842))
            page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))
            stream = content
            if image:
                pixel = pdf.make_stream(
                    b"\xff\x00\x00",
                    Type=pikepdf.Name.XObject,
                    Subtype=pikepdf.Name.Image,
                    Width=1,
                    Height=1,
                    ColorSpace=pikepdf.Name.DeviceRGB,
                    BitsPerComponent=8,
                )
                page.Resources.XObject = pikepdf.Dictionary(Im1=pixel)
                stream += "q 20 0 0 20 400 100 cm /Im1 Do Q\n"
            page.Contents = pdf.make_stream(stream.encode("cp1252"))
        pdf.save(path, encryption=encryption)
    return path


@pytest.fixture
def structured(tmp_path):
    first = (
        show(50, 800, 20, "Main Heading")
        + show(50, 770, 11, "The first paragraph runs over")
        + show(50, 756, 11, "two lines with a hyphen-")
        + show(50, 742, 11, "ated word.")
        + show(50, 710, 14, "Lists")
        + show(50, 690, 11, "• first bullet")
        + show(50, 676, 11, "• second bullet")
        + show(50, 662, 11, "1. numbered one")
        + show(50, 648, 11, "2. numbered two")
        + ruled_table([["Name", "Value"], ["alpha", "1"], ["beta", "2"]])
    )
    second = show(50, 800, 11, "Text on page two, with snake_case and *stars*.")
    return make_pdf(tmp_path / "doc.pdf", [first, second])


def test_markdown_keeps_headings_lists_and_tables(structured):
    result = convert(structured, "md")

    assert result.output.read_text(encoding="utf-8") == (
        "# Main Heading\n"
        "\n"
        "The first paragraph runs over two lines with a hyphenated word.\n"
        "\n"
        "## Lists\n"
        "\n"
        "- first bullet\n"
        "- second bullet\n"
        "1. numbered one\n"
        "2. numbered two\n"
        "\n"
        "| Name | Value |\n"
        "| --- | --- |\n"
        "| alpha | 1 |\n"
        "| beta | 2 |\n"
        "\n"
        "Text on page two, with snake\\_case and \\*stars\\*.\n"
    )
    report = result.report
    assert isinstance(report, FidelityReport)
    assert report.text_match == 1.0
    assert report.structure["tables"] == StructureCount(source=1, result=1)
    assert report.order_ok
    assert report.warnings == []


def test_plain_text(structured):
    result = convert(structured, "txt")

    text = result.output.read_text(encoding="utf-8")
    assert text.startswith("Main Heading\n\nThe first paragraph runs over two lines")
    assert "• first bullet\n• second bullet\n1. numbered one" in text
    assert "Name\tValue\nalpha\t1\nbeta\t2" in text
    assert text.endswith("snake_case and *stars*.\n")
    assert result.report is None


def test_list_items_with_hanging_indents(tmp_path):
    # Word's layout: the marker hangs left, the text and its wrapped lines align right of it.
    content = (
        show(54, 800, 11, "•")
        + show(72, 800, 11, "First item that is long and")
        + show(72, 786, 11, "wraps onto a second line.")
        + show(54, 772, 11, "•")
        + show(72, 772, 11, "Second item.")
        + show(54, 744, 11, "1. A step that goes on")
        + show(72, 730, 11, "over two lines.")
        + show(54, 702, 11, "A paragraph after the lists.")
    )
    text = convert(make_pdf(tmp_path / "lists.pdf", [content]), "md").output

    assert text.read_text(encoding="utf-8") == (
        "- First item that is long and wraps onto a second line.\n"
        "- Second item.\n"
        "1. A step that goes on over two lines.\n"
        "\n"
        "A paragraph after the lists.\n"
    )


def test_two_columns_are_read_column_by_column(tmp_path):
    content = show(50, 800, 18, "Two Columns")
    for column, x in (("Left", 50), ("Right", 310)):
        for line in range(1, 9):
            content += show(x, 760 - line * 14, 10, f"{column} column line {line} words")
    result = convert(make_pdf(tmp_path / "two.pdf", [content]), "md")

    text = result.output.read_text(encoding="utf-8")
    assert text.index("Left column line 8") < text.index("Right column line 1")
    assert isinstance(result.report, FidelityReport)
    assert result.report.order_ok


def test_report_names_images_it_did_not_keep(tmp_path):
    src = make_pdf(tmp_path / "image.pdf", [show(50, 800, 11, "A caption")], image=True)

    report = convert(src, "md").report

    assert isinstance(report, FidelityReport)
    assert report.structure["images"] == StructureCount(source=1, result=0)
    assert report.warnings == ["1 image not kept"]


def test_undecodable_characters_are_warned_once_not_counted_as_lost_words(tmp_path):
    src = make_pdf(tmp_path / "cid.pdf", [show(50, 800, 11, "Readable words on this page")])
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        # A subset CID font without a ToUnicode map: its glyphs have no known text.
        descriptor = pikepdf.Dictionary(
            Type=pikepdf.Name.FontDescriptor,
            FontName=pikepdf.Name("/ABCDEF+Subset"),
            Flags=4,
            FontBBox=[0, -200, 1000, 800],
            ItalicAngle=0,
            Ascent=800,
            Descent=-200,
            CapHeight=700,
            StemV=80,
        )
        cid_font = pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.CIDFontType2,
            BaseFont=pikepdf.Name("/ABCDEF+Subset"),
            CIDSystemInfo=pikepdf.Dictionary(Registry="Adobe", Ordering="Identity", Supplement=0),
            FontDescriptor=pdf.make_indirect(descriptor),
        )
        page = pdf.pages[0]
        page.Resources.Font.F2 = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Font,
                Subtype=pikepdf.Name.Type0,
                BaseFont=pikepdf.Name("/ABCDEF+Subset"),
                Encoding=pikepdf.Name("/Identity-H"),
                DescendantFonts=[pdf.make_indirect(cid_font)],
            )
        )
        glyphs = b"BT /F2 11 Tf 50 780 Td <001100120013> Tj ET\n"
        page.Contents = pdf.make_stream(page.Contents.read_bytes() + glyphs)
        pdf.save(src)

    report = convert(src, "md").report

    assert isinstance(report, FidelityReport)
    assert report.text_match == 1
    assert report.warnings == ["3 characters could not be decoded"]


def test_pages_option(structured):
    text = convert(structured, "txt", {"pages": "2"}).output.read_text(encoding="utf-8")
    assert text == "Text on page two, with snake_case and *stars*.\n"
    with pytest.raises(InvalidOptionsError, match="between 1 and 2"):
        convert(structured, "txt", {"pages": "3"})


def test_fidelity_check_can_be_turned_off(structured):
    assert convert(structured, "md", {"check_fidelity": False}).report is None


def test_encrypted_pdf(tmp_path):
    src = make_pdf(
        tmp_path / "locked.pdf",
        [show(50, 800, 11, "Secret text")],
        encryption=pikepdf.Encryption(user="user", owner="owner"),
    )
    with pytest.raises(PasswordRequired):
        convert(src, "txt")
    with pytest.raises(WrongPassword):
        convert(src, "txt", {"password": "wrong"})
    output = convert(src, "txt", {"password": "user"}).output
    assert output.read_text(encoding="utf-8") == "Secret text\n"


def test_pdf_without_text_is_invalid_input(tmp_path):
    with pytest.raises(InvalidInputError, match="no text"):
        convert(make_pdf(tmp_path / "blank.pdf", [""]), "md")


def test_unreadable_pdf_is_invalid_input(tmp_path):
    src = tmp_path / "broken.pdf"
    src.write_bytes(b"%PDF-1.4\n" + b"\0" * 64)
    with pytest.raises(InvalidInputError):
        convert(src, "md")
