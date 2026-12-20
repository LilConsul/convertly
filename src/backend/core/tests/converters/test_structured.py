import json
import plistlib
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

pytest.importorskip("tomli_w")
xmltodict = pytest.importorskip("xmltodict")
yaml = pytest.importorskip("yaml")

from convertly_core import errors  # noqa: E402
from convertly_core.engine.conversion import convert  # noqa: E402

SAMPLES = Path(__file__).parents[5] / "test-files" / "structured"
SEVERAL_DOCUMENTS = "several-documents.yaml"
NULL_IN_YAML = "compose.yaml"

DATA = {
    "title": "Größe",
    "count": 3,
    "ratio": 0.5,
    "on": True,
    "server": {"ports": [80, 443], "tags": [{"name": "a"}, {"name": "b"}]},
}


@pytest.fixture
def run(tmp_path):
    """Write `content` to a file called `name`, convert it and return the result's bytes."""

    def _run(name, content, target, **options):
        src = tmp_path / name
        src.write_bytes(content if isinstance(content, bytes) else content.encode())
        return convert(src, target, options, out_dir=tmp_path / "out").output.read_bytes()

    return _run


def test_round_trip_keeps_the_data(run):
    as_yaml = run("a.json", json.dumps(DATA), "yaml")
    as_toml = run("b.yaml", as_yaml, "toml")
    assert json.loads(run("c.toml", as_toml, "json")) == DATA
    as_plist = run("d.toml", as_toml, "plist")
    assert json.loads(run("e.plist", as_plist, "json")) == DATA


def test_binary_plist(run):
    data = plistlib.dumps({"a": [1, b"hi"]}, fmt=plistlib.FMT_BINARY)
    assert json.loads(run("a.plist", data, "json")) == {"a": [1, "aGk="]}


@pytest.mark.parametrize("target", ["toml", "plist"])
def test_null_fails_naming_the_key(run, target):
    with pytest.raises(errors.ConversionFailedError, match=r"null.*server\.ports\[1\]"):
        run("a.json", '{"server": {"ports": [1, null]}}', target)


@pytest.mark.parametrize("target", ["toml", "plist"])
@pytest.mark.parametrize(
    ("null", "expected"),
    [("empty", {"a": "", "b": [1, ""], "c": 2}), ("omit", {"b": [1], "c": 2})],
)
def test_null_option(run, target, null, expected):
    out = run("a.json", '{"a": null, "b": [1, null], "c": 2}', target, null=null)
    assert json.loads(run(f"b.{target}", out, "json")) == expected


def test_omit_needs_something_to_omit_from(run):
    with pytest.raises(errors.ConversionFailedError, match=r"null \(at the top level\)"):
        run("a.json", "null", "plist", null="omit")


def test_null_option_is_only_for_formats_without_null(run):
    with pytest.raises(errors.InvalidOptionsError):
        run("a.json", "{}", "yaml", null="omit")


@pytest.mark.parametrize("target", ["toml", "plist"])
def test_empty_xml_elements_are_empty_text_where_there_is_no_null(run, target):
    out = run("a.xml", "<r><a/><b>1</b></r>", target)
    assert json.loads(run(f"b.{target}", out, "json")) == {"r": {"a": "", "b": "1"}}


@pytest.mark.parametrize("target", ["json", "yaml", "toml", "xml", "plist"])
@pytest.mark.parametrize("name", sorted(p.name for p in SAMPLES.iterdir()))
def test_sample_files(tmp_path, name, target):
    """Real files: each converts to every format, except for the failures listed here."""

    def to_target():
        return convert(SAMPLES / name, target, out_dir=tmp_path).output

    if name == SEVERAL_DOCUMENTS:
        with pytest.raises(errors.InvalidInputError, match="documents"):
            to_target()
    elif name == NULL_IN_YAML and target in {"toml", "plist"}:
        with pytest.raises(errors.ConversionFailedError, match="null"):
            to_target()
    else:
        # Reading the result back proves that it is a valid file of its format.
        assert json.loads(
            convert(to_target(), "json", out_dir=tmp_path / "json").output.read_bytes()
        )


@pytest.mark.parametrize("content", ["[1, 2]", "5"])
def test_toml_needs_a_table_at_the_top(run, content):
    with pytest.raises(errors.ConversionFailedError, match="top level"):
        run("a.json", content, "toml")


def test_python_objects_in_yaml_are_rejected(run, tmp_path):
    marker = tmp_path / "ran"
    with pytest.raises(errors.InvalidInputError):
        run("a.yaml", f"!!python/object/apply:os.mkdir ['{marker.as_posix()}']", "json")
    assert not marker.exists()


def test_several_yaml_documents_fail(run):
    with pytest.raises(errors.InvalidInputError, match="2 YAML documents"):
        run("a.yaml", "a: 1\n---\nb: 2\n", "json")


def test_yaml_with_only_a_comment_is_null(run):
    assert json.loads(run("a.yaml", "# nothing\n", "json")) is None


def test_yaml_aliases_that_expand_too_far_fail(run):
    levels = ["a0: &a0 [x, x, x, x, x, x, x, x, x, x]"]
    levels += [f"a{i}: &a{i} [{', '.join([f'*a{i - 1}'] * 10)}]" for i in range(1, 10)]
    with pytest.raises(errors.InvalidInputError, match="expands"):
        run("a.yaml", "\n".join(levels), "json")


def test_yaml_merges_that_double_do_not_blow_up(run):
    levels = ["a0: &a0 {k: 1}"]
    levels += [f"a{i}: &a{i}\n  <<: [*a{i - 1}, *a{i - 1}]" for i in range(1, 40)]
    assert json.loads(run("a.yaml", "\n".join(levels), "json"))["a39"] == {"k": 1}


def test_yaml_that_contains_itself_fails(run):
    with pytest.raises(errors.InvalidInputError, match="nested too deeply"):
        run("a.yaml", "&a [*a]", "json")


def test_yaml_keys_become_text(run):
    out = json.loads(run("a.yaml", "2: a\ntrue: b\nnull: c\n2024-01-02: d\n", "json"))
    assert out == {"2": "a", "true": "b", "null": "c", "2024-01-02": "d"}


def test_keys_that_become_equal_fail(run):
    with pytest.raises(errors.ConversionFailedError, match=r"same text: s\.1"):
        run("a.yaml", 's: {1: a, "1": b}', "json")


def test_text_that_looks_like_another_type_stays_text_in_yaml(run):
    data = {"a": "yes", "b": "2024-01-02", "c": "1", "d": "x " * 200 + "y"}
    out = run("a.json", json.dumps(data), "yaml")
    assert yaml.safe_load(out) == data
    assert len(out.splitlines()) == 4  # long text is not folded


def test_nan_to_json_fails(run):
    with pytest.raises(errors.ConversionFailedError, match=r"nan \(at x\)"):
        run("a.toml", "x = nan", "json")


DATES = "a = 2024-01-02T03:04:05Z\nb = 2024-01-02T03:04:05\nc = 2024-01-02\nd = 03:04:05\n"


def test_dates(run):
    as_text = {
        "a": "2024-01-02T03:04:05+00:00",
        "b": "2024-01-02T03:04:05",
        "c": "2024-01-02",
        "d": "03:04:05",
    }
    assert json.loads(run("a.toml", DATES, "json")) == as_text
    # A plist date is a moment in UTC, so only `a` can be one.
    plist = plistlib.loads(run("b.toml", DATES, "plist"), aware_datetime=True)
    assert plist == as_text | {"a": datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)}
    back = run("d.yaml", run("c.toml", DATES, "yaml"), "toml")
    assert tomllib.loads(back.decode()) == tomllib.loads(DATES) | {"d": "03:04:05"}


def test_sort_keys_and_indent(run):
    src = '{"b": {"d": 1, "c": 2}, "a": 3}'
    assert run("a.json", src, "json", sort_keys=True, indent=4) == (
        b'{\n    "a": 3,\n    "b": {\n        "c": 2,\n        "d": 1\n    }\n}\n'
    )
    assert run("b.json", src, "yaml") == b"b:\n  d: 1\n  c: 2\na: 3\n"
    assert b"\n <b>\n  <d>1</d>\n" in run("c.json", src, "xml", indent=1)


def test_indent_is_not_for_plist(run):
    with pytest.raises(errors.InvalidOptionsError):
        run("a.json", "{}", "plist", indent=4)


def test_xml_to_json(run):
    out = run("a.xml", '<r id="7"><v>1</v><v>2</v><e/>text</r>', "json")
    assert json.loads(out) == {"r": {"@id": "7", "v": ["1", "2"], "e": None, "#text": "text"}}


def test_xml_round_trip_keeps_its_root(run):
    data = {"r": {"@id": "7", "v": ["1", "2"], "#text": "t"}}
    assert xmltodict.parse(run("a.json", json.dumps(data), "xml")) == data


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ({"a": 1, "b": True}, {"conf": {"a": "1", "b": "true"}}),
        ({"a": [1, 2]}, {"conf": {"a": ["1", "2"]}}),
        ([1, 2], {"conf": {"item": ["1", "2"]}}),
        (5, {"conf": "5"}),
        ({"@id": 1}, {"conf": {"@id": "1"}}),
        ({"a": 1}, {"a": "1"}),
        ({"a": [], "b": None}, {"conf": {"a": None, "b": None}}),
        ({"a": [[1, 2], [3]]}, {"conf": {"a": [{"item": ["1", "2"]}, {"item": "3"}]}}),
    ],
)
def test_xml_root_and_lists(run, content, expected):
    assert xmltodict.parse(run("a.json", json.dumps(content), "xml", root="conf")) == expected


def test_attribute_prefix(run):
    out = run("a.xml", '<r id="7"/>', "json", attribute_prefix="$")
    assert json.loads(out) == {"r": {"$id": "7"}}
    assert xmltodict.parse(run("b.json", out, "xml", attribute_prefix="$")) == {"r": {"@id": "7"}}


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ({"b c": 1}, {"key": {"@name": "b c", "#text": "1"}}),
        ({"1": None}, {"key": {"@name": "1"}}),
        ({"": "x"}, {"key": {"@name": "", "#text": "x"}}),
        ({"$s": {"b": 1, "@c": 2}}, {"key": {"@name": "$s", "@c": "2", "b": "1"}}),
        ({"$s": []}, {"key": {"@name": "$s"}}),
        (
            {"$s": [1, 2]},
            {"key": [{"@name": "$s", "#text": "1"}, {"@name": "$s", "#text": "2"}]},
        ),
        (
            {"key": 0, "$a": 1, "b": 2, "$c": 3},
            {
                "key": ["0", {"@name": "$a", "#text": "1"}, {"@name": "$c", "#text": "3"}],
                "b": "2",
            },
        ),
        # Only what can be an attribute is one.
        ({"@types/node": 1}, {"key": {"@name": "@types/node", "#text": "1"}}),
        ({"@b": {"c": 1}}, {"key": {"@name": "@b", "c": "1"}}),
        ({"#text": [1]}, {"key": {"@name": "#text", "#text": "1"}}),
        # The name of the key and an attribute called name do not overwrite each other.
        (
            {"$s": {"@name": "n"}},
            {"key": {"@name": "$s", "key": {"@name": "@name", "#text": "n"}}},
        ),
    ],
)
def test_keys_that_cannot_be_xml_names(run, content, expected):
    out = run("a.json", json.dumps({"a": content}), "xml")
    assert xmltodict.parse(out) == {"a": expected}


@pytest.mark.parametrize("key", ["test:unit", "a:b:c", ":a", "\U0001f600", "\u0132"])
def test_keys_that_xml_parsers_refuse_are_not_elements(run, key):
    """An undeclared namespace prefix, and letters only the newest XML edition allows."""
    out = run("a.json", json.dumps({"scripts": {key: "x"}}), "xml")
    named = ET.fromstring(out).find("key")
    assert named is not None
    assert (named.get("name"), named.text) == (key, "x")


def test_declared_namespaces_survive_a_round_trip(run):
    xml = '<a:r xmlns:a="u"><a:b xmlns:x="v" x:y="1"><x:c>2</x:c></a:b><a:b>3</a:b></a:r>'
    with_json = run("b.json", run("a.xml", xml, "json"), "xml")
    ET.fromstring(with_json)
    assert xmltodict.parse(with_json) == xmltodict.parse(xml)


@pytest.mark.parametrize("encoding", ["windows-1251", "koi8-r", "utf-8"])
@pytest.mark.parametrize(
    ("name", "body", "expected"),
    [
        (
            "a.xml",
            "<r>\u043f\u0440\u0438\u0432\u0435\u0442</r>",
            {"r": "\u043f\u0440\u0438\u0432\u0435\u0442"},
        ),
        (
            "a.plist",
            "<plist><string>\u043f\u0440\u0438\u0432\u0435\u0442</string></plist>",
            "\u043f\u0440\u0438\u0432\u0435\u0442",
        ),
    ],
)
def test_declared_xml_encoding(run, encoding, name, body, expected):
    content = f'<?xml version="1.0" encoding="{encoding}"?>{body}'.encode(encoding)
    assert json.loads(run(name, content, "json")) == expected


def test_unknown_declared_encoding_falls_back_to_utf8(run):
    xml = '<?xml version="1.0" encoding="unicode_escape"?><r>\\x41</r>'
    assert json.loads(run("a.xml", xml, "json")) == {"r": "\\x41"}


@pytest.mark.parametrize("target", ["yaml", "toml", "xml", "plist"])
def test_half_a_surrogate_pair_fails_naming_the_key(run, target):
    with pytest.raises(errors.ConversionFailedError, match=r"surrogate pair \(at a\)"):
        run("a.json", r'{"a": "\ud800"}', target)


@pytest.mark.parametrize("number", [2**64, -(2**63) - 1])
def test_plist_numbers_out_of_range_fail_naming_the_key(run, number):
    with pytest.raises(errors.ConversionFailedError, match=r"\(at a\)"):
        run("a.json", json.dumps({"a": number}), "plist")


def test_empty_list_at_the_top_is_an_empty_root(run):
    assert xmltodict.parse(run("a.json", "[]", "xml")) == {"root": None}


def test_a_stray_yaml_separator_is_not_a_document(run):
    assert json.loads(run("a.yaml", "a: 1\n---\n", "json")) == {"a": 1}


def test_invalid_files_say_what_is_wrong(run):
    with pytest.raises(errors.InvalidInputError, match="'!Ref' at line 1"):
        run("a.yaml", "a: !Ref Foo", "json")


def test_a_single_key_that_cannot_be_the_root_gets_one(run):
    out = run("a.json", '{"b c": 1}', "xml")
    assert xmltodict.parse(out) == {"root": {"key": {"@name": "b c", "#text": "1"}}}


def test_control_characters_to_xml_name_the_key(run):
    with pytest.raises(errors.ConversionFailedError, match=r"\(at a\.b\)"):
        run("a.json", json.dumps({"a": {"b": "\x01"}}), "xml")


def test_bad_root_is_an_option_error(run):
    with pytest.raises(errors.InvalidOptionsError):
        run("a.json", "{}", "xml", root="a b")


def test_xml_entities_are_rejected(run):
    with pytest.raises(errors.InvalidInputError, match="entities"):
        run("a.xml", '<!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>', "json")


def test_utf16_input(run):
    assert json.loads(run("a.xml", "<a>é</a>".encode("utf-16"), "json")) == {"a": "é"}


def test_the_known_format_is_used_when_the_name_says_nothing(tmp_path):
    """The worker converts stored files, whose names have no extension."""
    src = tmp_path / "blob"
    src.write_text("a: 1\n")
    out = convert(src, "json", source_format="yaml", out_dir=tmp_path / "out").output
    assert json.loads(out.read_bytes()) == {"a": 1}
