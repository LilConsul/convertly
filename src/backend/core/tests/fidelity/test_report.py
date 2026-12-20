from convertly_core.fidelity import count_tables, fidelity_report
from convertly_core.framework import StructureCount

PAGES = {
    1: "Annual report for the year with every figure the board approved",
    2: "Revenue grew in every region while costs stayed flat across the year",
    3: "The outlook expects steady growth and a new office in the spring",
}


def report(markdown, *, tables=0, images=0, undecoded=0):
    return fidelity_report(PAGES, markdown, tables=tables, images=images, undecoded=undecoded)


def test_faithful_markdown_scores_full_marks():
    markdown = "# " + PAGES[1] + "\n\n" + PAGES[2] + "\n\n- " + PAGES[3] + "\n"

    found = report(markdown)

    assert found.text_match == 1.0
    assert found.order_ok
    assert found.warnings == []
    assert found.structure["words"] == StructureCount(source=35, result=35)


def test_missing_page_is_flagged():
    found = report(PAGES[1] + "\n\n" + PAGES[3] + "\n")

    assert found.text_match < 0.9
    assert found.warnings == ["page 2: text missing"]


def test_escapes_do_not_split_words():
    found = fidelity_report(
        {1: "snake_case 1. *x*"}, "snake\\_case 1\\. \\*x\\*\n", tables=0, images=0, undecoded=0
    )
    assert found.text_match == 1.0


def test_lost_structure_and_undecoded_characters_are_warned():
    markdown = "\n\n".join(PAGES.values()) + "\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n"

    found = report(markdown, tables=3, images=1, undecoded=4)

    assert found.structure["tables"] == StructureCount(source=3, result=1)
    assert found.warnings == [
        "2 tables not kept",
        "1 image not kept",
        "4 characters could not be decoded",
    ]


def test_count_tables():
    assert count_tables("| a | b |\n|---|:---:|\n| 1 | 2 |\n\ntext | more\n") == 1
    assert count_tables("a paragraph\n\n---\n") == 0
