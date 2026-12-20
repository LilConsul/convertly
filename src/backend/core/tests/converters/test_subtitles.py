import codecs
import time

import pytest

from convertly_core import InvalidInputError, InvalidOptionsError, convert, validate_conversion

pysubs2 = pytest.importorskip("pysubs2")

# Whole frames at 25 fps and whole hundredths, so every format can keep them exactly.
CUES = [(1000, 2520), (3000, 4760)]
SRT = "1\n00:00:01,000 --> 00:00:02,520\nHello\n\n2\n00:00:03,000 --> 00:00:04,760\nWorld\n"


def _write(path, text, encoding="utf-8"):
    path.write_bytes(text.encode(encoding))
    return path


def _cues(path, fmt):
    subs = pysubs2.SSAFile.from_string(path.read_text("utf-8"), format_=fmt)
    return [(event.start, event.end) for event in subs if event.is_text]


@pytest.mark.parametrize(
    ("via", "options"), [("vtt", {}), ("ass", {}), ("ssa", {}), ("sub", {"fps": 25})]
)
def test_round_trip_keeps_timings(tmp_path, via, options):
    there = convert(_write(tmp_path / "in.srt", SRT), via, options).output
    back = convert(there, "srt", out_dir=tmp_path / "back").output
    assert _cues(back, "srt") == CUES
    assert "Hello" in back.read_text("utf-8")


def test_srt_and_vtt_keep_milliseconds(tmp_path):
    srt = _write(tmp_path / "in.srt", "1\n00:00:01,234 --> 00:00:02,501\nHi\n")
    vtt = convert(srt, "vtt").output
    assert "00:00:01.234 --> 00:00:02.501" in vtt.read_text("utf-8")
    assert _cues(convert(vtt, "srt", out_dir=tmp_path / "back").output, "srt") == [(1234, 2501)]


def test_source_format_comes_from_detection_not_the_name(tmp_path):
    """A stored upload has no suffix; ASS and SSA must still be read with their own fields."""
    subs = pysubs2.SSAFile()
    subs.styles["Default"].alignment = pysubs2.Alignment.TOP_CENTER
    subs.append(pysubs2.SSAEvent(start=1000, end=2000, text="Hi"))
    blob = _write(tmp_path / "blob", subs.to_string("ssa"))
    out = convert(blob, "ass", source_format="ssa", name="out.ass").output
    styles = pysubs2.SSAFile.from_string(out.read_text("utf-8"), format_="ass").styles
    assert styles["Default"].alignment == pysubs2.Alignment.TOP_CENTER


def test_legacy_encoding_needs_the_option(tmp_path):
    src = _write(tmp_path / "ru.srt", "1\n00:00:01,000 --> 00:00:02,000\nЖизнь\n", "cp1251")
    with pytest.raises(InvalidOptionsError) as caught:
        convert(src, "vtt")
    assert caught.value.errors[0]["loc"] == ("encoding",)
    out = convert(src, "vtt", {"encoding": "cp1251"}).output
    assert "Жизнь" in out.read_bytes().decode("utf-8")


def test_byte_order_mark_beats_the_encoding_option(tmp_path):
    src = tmp_path / "bom.srt"
    src.write_bytes(codecs.BOM_UTF8 + "1\n00:00:01,000 --> 00:00:02,000\nЖизнь\n".encode())
    out = convert(src, "vtt", {"encoding": "cp1251"}).output
    assert "Жизнь" in out.read_text("utf-8")


@pytest.mark.parametrize("encoding", ["base64", "no-such-codec"])
def test_rejects_what_is_not_a_text_encoding(encoding):
    with pytest.raises(InvalidOptionsError):
        validate_conversion("srt", "vtt", {"encoding": encoding})


def test_shift_moves_every_cue(tmp_path):
    early = "0\n00:00:00,500 --> 00:00:01,200\nGone\n\n"
    out = convert(_write(tmp_path / "in.srt", early + SRT), "srt", {"shift": -1.5}).output
    assert _cues(out, "srt") == [(0, 1020), (1500, 3260)]
    assert "Gone" not in out.read_text("utf-8")


def test_shift_past_every_cue_is_refused(tmp_path):
    with pytest.raises(InvalidOptionsError) as caught:
        convert(_write(tmp_path / "in.srt", SRT), "vtt", {"shift": -10})
    assert caught.value.errors[0]["loc"] == ("shift",)


@pytest.mark.parametrize(
    ("fmt", "head", "text"),
    [
        (
            "srt",
            "1\n00:00:01,000 --> 00:00:02,000\n",
            '{\\an8}<b>Tom</b> &amp; <font color="red">Jerry</font>\nC:\\new folder',
        ),
        (
            "vtt",
            "WEBVTT\n\n1\n00:00:01.000 --> 00:00:02.000\n",
            "<v Bob>Tom</v> &amp; <c.yellow>Jerry</c>\nline two",
        ),
    ],
)
def test_same_format_keeps_the_text(tmp_path, fmt, head, text):
    """Shifting must keep the text as it is: {\\an8}, <font> or <v>, and C:\\new is no line break."""
    out = convert(_write(tmp_path / f"in.{fmt}", f"{head}{text}\n"), fmt, {"shift": 1}).output
    assert text in out.read_text("utf-8")
    assert _cues(out, fmt) == [(2000, 3000)]


def test_other_formats_get_only_the_markup_they_understand(tmp_path):
    src = _write(tmp_path / "in.srt", "1\n00:00:01,000 --> 00:00:02,000\n{\\an8}<i>Hi</i>\n")
    assert "\n<i>Hi</i>\n" in convert(src, "vtt").output.read_text("utf-8")


@pytest.mark.parametrize("target", ["ass", "vtt"])
def test_windows_line_ends_leave_no_carriage_return(tmp_path, target):
    src = tmp_path / "in.srt"
    src.write_bytes(b"1\r\n00:00:01,000 --> 00:00:02,000\r\nfirst line\r\nsecond line\r\n\r\n")
    out = convert(src, target).output.read_bytes()
    assert b"first line" in out
    assert b"\r" not in out


KARAOKE = "<i.loud>two</i><00:03.500><c> three</c><00:03.800><c> four</c>"
VTT = (
    "WEBVTT\n\nintro\n00:01.000 --> 00:02.000\none\n\nNOTE secret comment\n\n"
    f"scene-2\n00:03.000 --> 00:04.000 align:start\n{KARAOKE}\n\n"
    "00:05.000 --> 00:06.000\nTom &amp; Jerry &lt;3\n"
)


def test_webvtt_gives_other_formats_only_the_cue_text(tmp_path):
    """Cue names and notes are left out, inline timestamps dropped and &amp; and the like read."""
    out = convert(_write(tmp_path / "in.vtt", VTT), "ass").output
    subs = pysubs2.SSAFile.from_string(out.read_text("utf-8"), format_="ass")
    assert [(event.start, event.end, event.text) for event in subs] == [
        (1000, 2000, "one"),
        (3000, 4000, "{\\i1}two{\\i0} three four"),
        (5000, 6000, "Tom & Jerry <3"),
    ]


def test_webvtt_to_webvtt_keeps_everything_but_moves_the_timestamps(tmp_path):
    """Cue names, notes and settings stay; inline timestamps move with the shift."""
    out = convert(_write(tmp_path / "in.vtt", VTT), "vtt", {"shift": 1}).output
    assert out.read_text("utf-8") == (
        "WEBVTT\n\nintro\n00:00:02.000 --> 00:00:03.000\none\n\nNOTE secret comment\n\n"
        "scene-2\n00:00:04.000 --> 00:00:05.000 align:start\n"
        "<i.loud>two</i><00:00:04.500><c> three</c><00:00:04.800><c> four</c>\n\n"
        "00:00:06.000 --> 00:00:07.000\nTom &amp; Jerry &lt;3\n"
    )


@pytest.mark.filterwarnings("error")  # pysubs2 warns when it has to clip a timestamp itself
def test_shift_keeps_inline_timestamps_from_going_before_the_start(tmp_path):
    src = _write(tmp_path / "in.vtt", f"WEBVTT\n\n00:03.000 --> 00:04.000\n{KARAOKE}\n")
    text = convert(src, "vtt", {"shift": -3.6}).output.read_text("utf-8")
    assert (
        "00:00:00.000 --> 00:00:00.400\n"
        "<i.loud>two</i><00:00:00.000><c> three</c><00:00:00.200><c> four</c>\n"
    ) in text


def test_webvtt_cues_are_read_as_a_browser_reads_them(tmp_path):
    """A line with an arrow starts a cue even without a blank line before it, and a cue whose
    timings cannot be read is left out with its text, so a stray arrow ends the cue before."""
    vtt = (
        "WEBVTT\n\n00:01.000 --> 00:02.000\none\n00:03.000 --> 00:04.000\ntwo\n\n"
        "00:05 --> 00:06\nno milliseconds\n\n00:07.000 --> 00:08.000\nthree\nNext --> Finish\n"
    )
    out = convert(_write(tmp_path / "in.vtt", vtt), "ass").output
    subs = pysubs2.SSAFile.from_string(out.read_text("utf-8"), format_="ass")
    assert [(event.start, event.end, event.text) for event in subs] == [
        (1000, 2000, "one"),
        (3000, 4000, "two"),
        (7000, 8000, "three"),
    ]


def test_webvtt_timings_are_read_strictly(tmp_path):
    """Two-digit milliseconds or text before the times make a browser skip the cue."""
    vtt = (
        "WEBVTT\n\n00:01.50 --> 00:02.000\nshort\n\nfoo 00:03.000 --> 00:04.000\nprefixed\n\n"
        "00:05.000 --> 00:06.000 line:0 00:07.000\nkept\n"
    )
    out = convert(_write(tmp_path / "in.vtt", vtt), "ass").output
    subs = pysubs2.SSAFile.from_string(out.read_text("utf-8"), format_="ass")
    assert [(event.start, event.end, event.text) for event in subs] == [(5000, 6000, "kept")]


def test_srt_cues_are_read_one_by_one(tmp_path):
    """A cue with unreadable timings is left out with its text; the cue before keeps its own."""
    srt = (
        "1\n00:00:01,000 --> 00:00:02,000\none\n\n2\n00:03,000 --> 00:04,000\nbroken\n\n"
        "3\n00:00:05,000 --> 00:00:06,000\nthree\n4\n00:00:07,000 --> 00:00:08,000\nfour\n"
    )
    out = convert(_write(tmp_path / "in.srt", srt), "vtt").output
    assert out.read_text("utf-8") == (
        "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\none\n\n"
        "00:00:05.000 --> 00:00:06.000\nthree\n\n00:00:07.000 --> 00:00:08.000\nfour\n"
    )


HEADS = {
    "srt": "1\n00:00:01,000 --> 00:00:02,000\n",
    "vtt": "WEBVTT\n\n00:01.000 --> 00:02.000\n",
    "sub": "{1}{1}25\n{25}{50}",
}


def _one_cue(fmt, text):
    if fmt in HEADS:
        return f"{HEADS[fmt]}{text}\n"
    subs = pysubs2.SSAFile()
    subs.append(pysubs2.SSAEvent(start=1000, end=2000, text=text))
    return subs.to_string(fmt)


def _cue_text(out, fmt):
    text = out.read_text("utf-8")
    if fmt == "ass":
        return pysubs2.SSAFile.from_string(text, format_=fmt)[0].text
    if fmt == "sub":
        return text.splitlines()[1].split("}", 2)[2]
    return text.split("-->", 1)[1].split("\n", 1)[1].rstrip("\n")


@pytest.mark.parametrize(
    ("source", "text", "target", "expected"),
    [
        ("srt", "<b>Bold</b> & {laughs}", "vtt", "<b>Bold</b> &amp; {laughs}"),
        ("srt", "<i>C:\\</i>", "vtt", "<i>C:\\</i>"),
        ("vtt", "<b>if</b> (x) { return y; }", "srt", "<b>if</b> (x) { return y; }"),
        ("vtt", "{ return y; }", "ass", "\\{ return y; }"),
        ("ass", "{\\b700}Bold{\\b0} \\{laughs\\}", "srt", "<b>Bold</b> {laughs}"),
        ("sub", "{y:i}one|two {laughs}", "srt", "<i>one</i>\ntwo {laughs}"),
        ("srt", "<i>one</i>\n<b>two</b> {laughs}", "sub", "{y:i}one|two {laughs}"),
        ("ass", "{\\b1}a{\\i1}b{\\b0}c", "srt", "<b>a<i>b</i></b><i>c</i>"),
        ("ass", "{\\i1}one{\\r}two", "srt", "<i>one</i>two"),
        ("sub", "{Y:i}one|two", "srt", "<i>one</i>\n<i>two</i>"),
    ],
)
def test_conversion_keeps_styles_and_braces(tmp_path, source, text, target, expected):
    """Styles carry over properly nested, braces stay text, and so does a backslash unless it is
    before N, n or h."""
    src = _write(tmp_path / f"in.{source}", _one_cue(source, text))
    options = {"fps": 25} if target == "sub" else {}
    assert _cue_text(convert(src, target, options).output, target) == expected


@pytest.mark.parametrize(
    "block",
    [f"NOTE {'x' * 100_000}", f"00:03.000 --> 00:04.000\n{'<' * 5_000}"],
    ids=["long-note", "unclosed-tags"],
)
def test_long_webvtt_lines_are_read_quickly(tmp_path, block):
    """The patterns must not backtrack over a long line: these took seconds to minutes."""
    src = _write(tmp_path / "in.vtt", f"WEBVTT\n\n{block}\n\n00:01.000 --> 00:02.000\nHi\n")
    start = time.perf_counter()
    convert(src, "srt")
    assert time.perf_counter() - start < 1.5


def test_text_is_escaped_for_webvtt(tmp_path):
    src = _write(tmp_path / "in.srt", "1\n00:00:01,000 --> 00:00:02,000\nTom & Jerry <3\n")
    assert "\nTom &amp; Jerry &lt;3\n" in convert(src, "vtt").output.read_text("utf-8")


@pytest.mark.parametrize(
    ("source", "target", "options"),
    [("srt", "sub", {}), ("srt", "vtt", {"fps": 25}), ("ass", "srt", {"fps": 25})],
)
def test_fps_only_where_microdvd_needs_it(source, target, options):
    with pytest.raises(InvalidOptionsError) as caught:
        validate_conversion(source, target, options)
    assert caught.value.errors[0]["loc"] == ("fps",)


def test_microdvd_output_states_its_frame_rate(tmp_path):
    out = convert(_write(tmp_path / "in.srt", SRT), "sub", {"fps": 25}).output
    assert out.read_text("utf-8").splitlines()[:2] == ["{1}{1}25.0", "{25}{63}Hello"]


def test_microdvd_input_without_frame_rate_needs_fps(tmp_path):
    src = _write(tmp_path / "in.sub", "{25}{50}Hi\n")
    with pytest.raises(InvalidOptionsError) as caught:
        convert(src, "srt")
    assert caught.value.errors[0]["loc"] == ("fps",)
    assert _cues(convert(src, "srt", {"fps": 25}).output, "srt") == [(1000, 2000)]


def test_microdvd_frame_rate_in_the_file_wins(tmp_path):
    src = _write(tmp_path / "in.sub", "{1}{1}50\n{50}{100}Hi\n")
    assert _cues(convert(src, "srt", {"fps": 25}).output, "srt") == [(1000, 2000)]


BAD_TIMESTAMP_ASS = (
    "[Script Info]\n\n[V4+ Styles]\n\n[Events]\n"
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    "Dialogue: 0,soon,0:00:02.00,Default,,0,0,0,,Hi\n"
)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("bad.ass", BAD_TIMESTAMP_ASS),
        ("bad.srt", "1\n00:00:01,000 --> soon\nHi\n"),
        ("bad.vtt", "WEBVTT\n\n00:01 --> 00:02\nHi\n"),
        ("empty.vtt", "WEBVTT\n"),
    ],
)
def test_rejects_unreadable_or_empty_input(tmp_path, name, text):
    with pytest.raises(InvalidInputError):
        convert(_write(tmp_path / name, text), "srt")
