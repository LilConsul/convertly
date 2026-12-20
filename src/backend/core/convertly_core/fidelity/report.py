"""Build a `FidelityReport` by comparing the text of each PDF page with the Markdown made from it."""

import re
from collections import Counter
from typing import TYPE_CHECKING

from convertly_core.fidelity.text import order_kept, text_match, words
from convertly_core.framework.models import FidelityReport, StructureCount

if TYPE_CHECKING:
    from collections.abc import Mapping

# A page whose words are less than half in the result counts as missing from it.
_PAGE_KEPT = 0.5

_TABLE_DELIMITER = re.compile(r"^ *\|(?: *:?-+:? *\|)+ *$", re.MULTILINE)
_IMAGE = re.compile(r"!\[")
# A backslash before ASCII punctuation only escapes it: "snake\_case" is the word "snake_case".
_ESCAPED = re.compile(r"\\([!-/:-@\[-`{-~])")


def count_tables(markdown: str) -> int:
    """Tables in `markdown`, counted by their delimiter rows (``| --- | --- |``)."""
    return len(_TABLE_DELIMITER.findall(markdown))


def count_images(markdown: str) -> int:
    """Images in `markdown` (``![alt](src)``)."""
    return len(_IMAGE.findall(markdown))


def fidelity_report(
    pages: Mapping[int, str], markdown: str, *, tables: int, images: int, undecoded: int
) -> FidelityReport:
    """Compare PDF pages with the Markdown extracted from them.

    Args:
        pages: The text of each page, by its one-based number, in the order the PDF stores it.
        markdown: The extracted Markdown.
        tables: Tables found in the PDF.
        images: Images in the PDF.
        undecoded: Characters of the PDF with no known Unicode value.
    """
    page_words = {number: words(text) for number, text in pages.items()}
    source = [word for found in page_words.values() for word in found]
    result = words(_ESCAPED.sub(r"\1", markdown))
    in_result = Counter(result)

    structure = {
        "words": StructureCount(source=len(source), result=len(result)),
        "tables": StructureCount(source=tables, result=count_tables(markdown)),
        "images": StructureCount(source=images, result=count_images(markdown)),
    }
    warnings = [
        f"page {number}: text missing"
        for number, found in page_words.items()
        if found and (Counter(found) & in_result).total() < _PAGE_KEPT * len(found)
    ]
    for name, noun in (("tables", "table"), ("images", "image")):
        count = structure[name]
        if count.result < count.source:
            warnings.append(_count(count.source - count.result, noun) + " not kept")
    order_ok = order_kept(source, result)
    if not order_ok:
        warnings.append("text order differs from the PDF")
    if undecoded:
        warnings.append(_count(undecoded, "character") + " could not be decoded")

    return FidelityReport(
        text_match=text_match(source, result),
        structure=structure,
        order_ok=order_ok,
        warnings=warnings,
    )


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"
