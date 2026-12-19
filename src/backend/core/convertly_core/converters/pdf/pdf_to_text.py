"""Extract the text of a PDF as plain text or Markdown."""

import re
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Literal, override

from pydantic import Field

from convertly_core.converters.pdf.base import PdfConverter, select_pages
from convertly_core.errors import InvalidInputError
from convertly_core.framework import Module, register
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.options import PageRange, only_for

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence
    from pathlib import Path

    from pdfminer.layout import LTComponent, LTTextLine
    from pdfplumber.page import Page
    from pdfplumber.pdf import PDF

    from convertly_core.framework.models import FidelityReport

    type _Box = tuple[float, float, float, float]

# Lay out the text inside figures too: some writers put a whole page in one.
_LAPARAMS = {"all_texts": True}
# A line this much larger than the body text is a heading.
_HEADING_RATIO = 1.15
# Bullets (including the hyphen bullet and en dash) or "1." and "1)".
_MARKER = r"[•◦▪‣\u2043●○■□\u2013*·-]|\d{1,3}[.)]"
# A list item: its marker, then its text.
_LIST_ITEM = re.compile(rf"(?P<marker>{_MARKER})\s+(?P<text>\S.*)")
# A marker alone on its line, as pdfminer leaves a bullet hung left of its text.
_LONE_MARKER = re.compile(_MARKER)
# Points a line must start right of an item's marker to carry the item on.
_INDENT = 1.0
_UNDECODED = re.compile(r"\(cid:\d+\)")
_INLINE_MARK = re.compile(r"[\\`*_\[\]<>|&]")
_BLOCK_MARK = re.compile(r"^[#+=~-]")
_ORDERED_MARK = re.compile(r"^(\d+)([.)])")


@register
class PdfToTextConverter(PdfConverter):
    """Extract the text. Markdown also keeps headings, lists and tables with ruled lines.

    Scanned pages are pictures of text, which this does not read.
    """

    name = "pdf_to_text"
    label = "PDF to text"
    targets = frozenset({"txt", "md"})
    requires = (Module("pdfplumber", extra="pdf"),)
    # Layout analysis is pure Python: its time follows the page count, not the file size.
    queue = "slow"

    pages: PageRange | None = None
    """One-based page numbers or ranges, such as 1-3,5. Defaults to all pages."""
    check_fidelity: bool = Field(default=True, json_schema_extra=only_for("md"))
    """Compare the Markdown with the PDF and report how close it is: an estimate."""

    @override
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        import pdfplumber
        from pdfminer.pdfdocument import PDFPasswordIncorrect
        from pdfplumber.utils.exceptions import PdfminerException

        markdown = target == "md"
        try:
            with pdfplumber.open(src, password=self._password_value(), laparams=_LAPARAMS) as pdf:
                document = self._read(pdf, fidelity=markdown and self.check_fidelity)
        except PdfminerException as exc:
            if exc.args and isinstance(exc.args[0], PDFPasswordIncorrect):
                error = self._password_error()
            else:
                error = InvalidInputError("Cannot read this PDF.")
            raise error from None
        if not document.parts:
            raise InvalidInputError(
                "This PDF has no text to extract: scanned pages are pictures of text."
            )
        out = work_dir / f"out.{target}"
        text = document.markdown() if markdown else document.text()
        out.write_text(text, encoding="utf-8", newline="\n")
        report = document.report(text) if markdown and self.check_fidelity else None
        return ConverterOutput(files=[out], report=report)

    def _read(self, pdf: PDF, *, fidelity: bool) -> _Document:
        numbers = select_pages(self.pages, len(pdf.pages))
        document = _Document()
        for index, number in enumerate(numbers):
            self.report_progress(index / len(numbers), "extract")
            with closing(pdf.pages[number - 1]) as page:
                document.add(page, number, fidelity=fidelity)
        return document


@dataclass(frozen=True, slots=True)
class _Line:
    text: str
    size: float
    x0: float
    # Bottom and top, in PDF units from the foot of the page.
    y0: float
    y1: float


@dataclass(slots=True)
class _Block:
    """A heading, list item or paragraph, as the lines it was read from."""

    kind: Literal["heading", "item", "paragraph"]
    lines: list[str]
    size: float = 0.0
    marker: str = ""
    indent: float = 0.0

    @property
    def text(self) -> str:
        return _join(self.lines)


@dataclass(frozen=True, slots=True)
class _Table:
    rows: list[list[str]]


@dataclass(slots=True)
class _Document:
    """What the selected pages hold, read page by page, then written as text or Markdown."""

    # Boxes of lines in reading order, with each table where its first line was.
    parts: list[list[_Line] | _Table] = field(default_factory=list)
    # Characters per font size, rounded to half a point: the commonest is the body text.
    sizes: Counter[float] = field(default_factory=Counter)
    # For the fidelity report: page texts in the PDF's own order, and what it counted.
    pages: dict[int, str] = field(default_factory=dict)
    tables: int = 0
    images: int = 0
    undecoded: int = 0

    def add(self, page: Page, number: int, *, fidelity: bool) -> None:
        tables: list[tuple[_Box, list[list[str]]]] = [
            (table.bbox, rows)
            for table in page.find_tables()
            if len(rows := _cells(table.extract())) > 1 and len(rows[0]) > 1
        ]
        self.tables += len(tables)
        start = len(self.parts)
        placed: set[int] = set()
        for item in _walk(page.layout):
            if item is None:
                self.images += 1
                continue
            box: list[_Line] = []
            for line in item:
                centre = ((line.x0 + line.x1) / 2, (line.y0 + line.y1) / 2)
                inside = _table_at([bbox for bbox, _ in tables], page.point2coord(centre))
                if inside is None:
                    if (read := self._line(line)) is not None:
                        box.append(read)
                    continue
                self._count(line)
                if inside not in placed:
                    placed.add(inside)
                    if box:
                        self._append(box, start)
                        box = []
                    self.parts.append(_Table(tables[inside][1]))
            if box:
                self._append(box, start)
        self.parts.extend(_Table(rows) for i, (_, rows) in enumerate(tables) if i not in placed)
        if fidelity:
            # Characters with no known text are warned about once, not counted as lost words.
            words = " ".join(word["text"] for word in page.extract_words(use_text_flow=True))
            self.pages[number] = _UNDECODED.sub("", words)

    def _append(self, box: list[_Line], start: int) -> None:
        """Add a box of lines, joining it to the page's previous box if it splits a list item.

        pdfminer splits list items with hanging indents into a box for the marker and one for the
        text, or puts the wrapped lines in their own box. The page's parts begin at `start`.
        """
        previous = self.parts[-1] if len(self.parts) > start else None
        if isinstance(previous, list):
            last, first = previous[-1], box[0]
            if _LONE_MARKER.fullmatch(last.text) and _beside(last, first):
                previous[-1] = replace(first, text=f"{last.text} {first.text}", x0=last.x0)
                previous.extend(box[1:])
                return
            if _continues_item(previous, first):
                previous.extend(box)
                return
        self.parts.append(box)

    def _line(self, line: LTTextLine) -> _Line | None:
        from pdfminer.layout import LTChar

        chars = [c for c in line if isinstance(c, LTChar)]
        sizes = Counter(round(c.size * 2) / 2 for c in chars if c.get_text().strip())
        text = _UNDECODED.sub("", line.get_text()).strip()
        self._count(line)
        if not text or not sizes:
            return None
        self.sizes.update(sizes)
        return _Line(" ".join(text.split()), sizes.most_common(1)[0][0], line.x0, line.y0, line.y1)

    def _count(self, line: LTTextLine) -> None:
        self.undecoded += len(_UNDECODED.findall(line.get_text()))

    def blocks(self) -> Iterator[_Block | _Table]:
        body = max(self.sizes, key=self.sizes.__getitem__, default=0.0)
        for part in self.parts:
            if isinstance(part, _Table):
                yield part
            else:
                yield from _blocks(part, body * _HEADING_RATIO)

    def markdown(self) -> str:
        blocks = list(self.blocks())
        sizes = sorted({b.size for b in blocks if isinstance(b, _Block) and b.kind == "heading"})
        levels = {size: min(6, len(sizes) - i) for i, size in enumerate(sizes)}
        return _write(blocks, lambda block: _markdown(block, levels))

    def text(self) -> str:
        return _write(self.blocks(), _plain)

    def report(self, markdown: str) -> FidelityReport:
        from convertly_core.fidelity import fidelity_report

        return fidelity_report(
            self.pages,
            markdown,
            tables=self.tables,
            images=self.images,
            undecoded=self.undecoded,
        )


def _walk(container: Iterable[LTComponent]) -> Iterator[Iterable[LTTextLine] | None]:
    """The text boxes in reading order, and None for each image, looking inside figures."""
    from pdfminer.layout import LTContainer, LTImage, LTTextBox

    for item in container:
        if isinstance(item, LTTextBox):
            yield item
        elif isinstance(item, LTImage):
            yield None
        elif isinstance(item, LTContainer):
            yield from _walk(item)


def _table_at(boxes: Sequence[_Box], point: tuple[float, float]) -> int | None:
    """The index of the table box (x0, top, x1, bottom) that holds `point`, if any."""
    x, y = point
    for index, (x0, top, x1, bottom) in enumerate(boxes):
        if x0 <= x <= x1 and top <= y <= bottom:
            return index
    return None


def _beside(marker: _Line, line: _Line) -> bool:
    """Whether `line` starts right of `marker`, at the same height."""
    return line.x0 > marker.x0 and line.y0 < marker.y1 and marker.y0 < line.y1


def _below(upper: _Line, lower: _Line) -> bool:
    """Whether `lower` is the next line under `upper`: less than a line height below it."""
    return (lower.y0 + lower.y1) / 2 < upper.y0 and upper.y0 - lower.y1 < upper.y1 - upper.y0


def _continues_item(lines: Sequence[_Line], line: _Line) -> bool:
    """Whether `line` carries on the list item still open at the end of `lines`.

    It must be right below them, in the item's font size, indented past its marker like every line
    since, and not an item itself.
    """
    if _LIST_ITEM.fullmatch(line.text) or not _below(lines[-1], line):
        return False
    starts = [i for i, earlier in enumerate(lines) if _LIST_ITEM.fullmatch(earlier.text)]
    if not starts:
        return False
    item = lines[starts[-1]]
    rest = [*lines[starts[-1] + 1 :], line]
    return line.size == item.size and all(later.x0 > item.x0 + _INDENT for later in rest)


def _cells(rows: Sequence[Sequence[str | None]]) -> list[list[str]]:
    """Table rows as single-line strings; a merged cell's empty neighbours become blank."""
    return [[" ".join((cell or "").split()) for cell in row] for row in rows if any(row)]


def _blocks(lines: Sequence[_Line], heading_size: float) -> Iterator[_Block]:
    """Split one box of lines into headings, list items and paragraphs."""
    block: _Block | None = None
    for line in lines:
        if line.size >= heading_size:
            if block is not None and block.kind == "heading" and block.size == line.size:
                block.lines.append(line.text)
                continue
            new = _Block("heading", [line.text], size=line.size)
        elif match := _LIST_ITEM.fullmatch(line.text):
            new = _Block("item", [match["text"]], marker=match["marker"], indent=line.x0)
        elif block is not None and (
            block.kind == "paragraph" or (block.kind == "item" and line.x0 > block.indent + _INDENT)
        ):
            block.lines.append(line.text)
            continue
        else:
            new = _Block("paragraph", [line.text])
        if block is not None:
            yield block
        block = new
    if block is not None:
        yield block


def _join(lines: Sequence[str]) -> str:
    """Join wrapped lines, dropping the hyphen of a word broken across them."""
    text = lines[0]
    for line in lines[1:]:
        if text.endswith("\u00ad") or (
            len(text) > 1 and text[-1] == "-" and text[-2].isalpha() and line[:1].islower()
        ):
            text = text[:-1] + line
        else:
            text += " " + line
    return text


def _write(blocks: Iterable[_Block | _Table], render: Callable[[_Block | _Table], str]) -> str:
    """Render each block; list items are one line apart, everything else a blank line."""
    out: list[str] = []
    previous: _Block | _Table | None = None
    for block in blocks:
        if out:
            items = _is_item(previous) and _is_item(block)
            out.append("\n" if items else "\n\n")
        out.append(render(block))
        previous = block
    return "".join(out) + "\n"


def _is_item(block: _Block | _Table | None) -> bool:
    return isinstance(block, _Block) and block.kind == "item"


def _plain(block: _Block | _Table) -> str:
    if isinstance(block, _Table):
        return "\n".join("\t".join(row) for row in block.rows)
    if block.kind == "item":
        return f"{block.marker} {block.text}"
    return block.text


def _markdown(block: _Block | _Table, levels: dict[float, int]) -> str:
    if isinstance(block, _Table):
        width = max(len(row) for row in block.rows)
        rows = [[_escape(cell) for cell in row] + [""] * (width - len(row)) for row in block.rows]
        lines = [rows[0], ["---"] * width, *rows[1:]]
        return "\n".join("| " + " | ".join(row) + " |" for row in lines)
    text = _escape(block.text)
    if block.kind == "heading":
        return "#" * levels[block.size] + " " + text
    if block.kind == "item":
        if block.marker[-1] in ".)":
            return f"{block.marker[:-1]}. {text}"
        return f"- {text}"
    return text


def _escape(text: str) -> str:
    """Escape what Markdown would read as formatting, so the text shows as it was."""
    text = _INLINE_MARK.sub(r"\\\g<0>", text)
    text = _BLOCK_MARK.sub(r"\\\g<0>", text)
    return _ORDERED_MARK.sub(r"\1\\\2", text)
