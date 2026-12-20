import pytest

from convertly_core.fidelity import order_kept, text_match, words


def test_words_ignore_case_markup_and_line_break_hyphens():
    assert words("## Conver-\nsion of the ﬁle, ÉTÉ and soft\u00adhyphen.") == [
        "conversion",
        "of",
        "the",
        "file",
        "été",
        "and",
        "softhyphen",
    ]


@pytest.mark.parametrize(
    ("source", "result", "expected"),
    [
        ("a b c d", "d c b a", 1.0),
        ("a b c d", "a b", 2 * 2 / 6),
        ("a b", "c d", 0.0),
        ("", "", 1.0),
        ("a a b", "a b b", 2 * 2 / 6),
    ],
)
def test_text_match(source, result, expected):
    assert text_match(source.split(), result.split()) == pytest.approx(expected)


LEFT = [f"left line {n} alpha" for n in range(1, 9)]
RIGHT = [f"right line {n} beta" for n in range(1, 9)]


def test_order_kept_when_columns_are_read_one_after_the_other():
    source = words(" ".join(LEFT + RIGHT))
    assert order_kept(source, source)


def test_order_lost_when_columns_are_read_line_by_line():
    source = words(" ".join(LEFT + RIGHT))
    interleaved = words(" ".join(line for pair in zip(LEFT, RIGHT, strict=True) for line in pair))
    assert text_match(source, interleaved) == 1.0
    assert not order_kept(source, interleaved)


def test_order_kept_without_anchors():
    assert order_kept(["a", "b"], ["b", "a"])
