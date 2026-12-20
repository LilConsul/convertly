"""Compare two texts word by word, ignoring case, layout, markup and line-break hyphens."""

import re
import unicodedata
from bisect import bisect_left
from collections import Counter
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

# A hyphen between two letters, with the line break that may follow it: "conver- sion" and
# "well-known" both lose it, so a word split across lines matches the joined word.
_SPLIT_WORD = re.compile(r"(?<=[^\W\d_])-\s*(?=[^\W\d_])")
_NON_WORD = re.compile(r"\W+")

# Share of anchors that must already be in order for `order_kept` to accept the text: a few
# moved lines (a caption, a footnote) pass, two columns read line by line do not.
ORDER_THRESHOLD = 0.9


def words(text: str) -> list[str]:
    """The words of `text`, normalized so the same text from different sources compares equal."""
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "").casefold()
    return _NON_WORD.sub(" ", _SPLIT_WORD.sub("", text)).split()


def text_match(source: Sequence[str], result: Sequence[str]) -> float:
    """How many words the two lists share, 0 to 1, whatever their order (the Dice coefficient)."""
    if not source and not result:
        return 1.0
    shared = (Counter(source) & Counter(result)).total()
    return 2 * shared / (len(source) + len(result))


def order_kept(source: Sequence[str], result: Sequence[str]) -> bool:
    """Whether `result` keeps the order of `source`.

    Anchors are the word triples that occur once in each list. The text is in order when at
    least `ORDER_THRESHOLD` of them, read in the result's order, rise in the source's order.
    Without anchors there is nothing to compare, and the order counts as kept.
    """
    in_source = _unique_triples(source)
    positions = [in_source[t] for t in _unique_triples(result) if t in in_source]
    if not positions:
        return True
    return _longest_rise(positions) / len(positions) >= ORDER_THRESHOLD


def _unique_triples(text: Sequence[str]) -> dict[tuple[str, str, str], int]:
    """Each word triple that occurs once, with its position, in the order they occur."""
    triples = list(zip(text, text[1:], text[2:], strict=False))
    seen = Counter(triples)
    return {triple: index for index, triple in enumerate(triples) if seen[triple] == 1}


def _longest_rise(values: Sequence[int]) -> int:
    """Length of the longest strictly increasing subsequence."""
    tails: list[int] = []
    for value in values:
        index = bisect_left(tails, value)
        if index == len(tails):
            tails.append(value)
        else:
            tails[index] = value
    return len(tails)
