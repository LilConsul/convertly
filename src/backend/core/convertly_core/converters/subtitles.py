"""Subtitle conversion: srt, vtt and sub are read and written here, ass and ssa with pysubs2."""

import codecs
import html
import math
import re
from dataclasses import dataclass
from itertools import groupby
from operator import attrgetter
from typing import TYPE_CHECKING, Annotated, override

from pydantic import AfterValidator, Field, FiniteFloat, ValidationInfo, field_validator

from convertly_core.errors import ErrorDetail, InvalidInputError, InvalidOptionsError
from convertly_core.formats.detection import text_encoding
from convertly_core.framework import Module, register
from convertly_core.framework.converter import Converter
from convertly_core.framework.models import ConverterOutput

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from pathlib import Path

    from pysubs2 import SSAFile, SSAStyle

_FORMATS = frozenset({"srt", "vtt", "ass", "ssa", "sub"})
_SUBSTATION = frozenset({"ass", "ssa"})
"""The formats left to pysubs2, whose text holds SubStation override blocks."""
_PLAIN: frozenset[str] = frozenset()
_THINNEST, _BOLD = 100, 600
"""The SubStation bold tag takes 0, 1 or a font weight; a weight from 600 up is bold."""
_SHIFT_ERROR = "The shift moves every subtitle before the start."

_SRT_TIME = r"(\d+):(\d{1,2}):(\d{1,2})(?:[,.](\d{1,3}))?"
_SRT_CUE = re.compile(
    rf"^(?:[ \t]*\d+[ \t]*\n)?[ \t]*{_SRT_TIME}[ \t]*-->[ \t]*{_SRT_TIME}(?:[ \t].*)?$",
    re.MULTILINE,
)
"""An SRT timing line, with the cue number above it when there is one."""
_SRT_GAP = re.compile(r"\n[ \t]*\n(?=[ \t]*\d+[ \t]*(?:\n|\Z)|[^\n]*-->)")
"""A blank line before a cue number or an arrow, where the text of a cue ends even when the next
cue cannot be read."""
_VTT_TIME = r"(?:(\d+):)?([0-5]\d):([0-5]\d)\.(\d{3})(?!\d)"
_VTT_TIMING = re.compile(rf"[ \t\f]*{_VTT_TIME}[ \t\f]*-->[ \t\f]*{_VTT_TIME}(?P<settings>.*)")
"""A WebVTT timing line as a browser reads it; whatever follows the end time is cue settings."""
_VTT_TIMESTAMP = re.compile(rf"<{_VTT_TIME}>")
"""A WebVTT inline timestamp such as `<00:03.500>`."""
_SUB_LINE = re.compile(r"\s*\{ *(\d+) *\} *\{ *(\d+) *\}(.*)")
_SUB_CODE = re.compile(r"\{([A-Za-z]):([^{}]*+)\}")
"""A MicroDVD control code such as `{y:i}` or `{c:$0000FF}`."""

# The markup of each format. Possessive, so text full of unclosed tags or braces takes linear time.
_SRT_MARKUP = re.compile(
    r"<(/?)([a-zA-Z][a-zA-Z0-9]*+)[^<>]*+>|\{(\\[^{}]*+)\}|\\([Nnh])|[^<{\\]++|[<{\\]"
)
_VTT_MARKUP = re.compile(r"<(/?)([^\s./<>]*+)[^<>]*+>|[^<]++|<")
_SSA_MARKUP = re.compile(r"\\([Nnh{}])|\{([^{}]*+)\}|[^{\\]++|[{\\]")
_STYLE_TAG = re.compile(r"\\([bius])(\d{0,9}+)(?![\da-zA-Z])|\\r([^\\]*+)")
"""A SubStation tag that sets bold, italic, underline or strikeout, or goes back to a style."""


@dataclass(frozen=True)
class _Override:
    r"""A SubStation override block without its braces, such as `\i1\an8`."""

    tags: str


# Plain text, with real line breaks and no-break spaces, or an override block.
type _Piece = str | _Override
# Text and the letters of the styles it has: bold, italic, underline and strikeout.
type _Run = tuple[str, frozenset[str]]


@dataclass
class _Cue:
    """A subtitle, timed in milliseconds; WebVTT also gives it a name and settings."""

    start: int
    end: int
    text: str
    identifier: str = ""
    settings: str = ""


def _text_codec(name: str) -> str:
    try:
        b"-".decode(name, "ignore")  # empty input would skip the codec lookup
    except LookupError:
        raise ValueError(f"{name} is not a text encoding") from None
    return codecs.lookup(name).name


TextCodec = Annotated[str, AfterValidator(_text_codec)]
FrameRate = Annotated[float, Field(gt=0, allow_inf_nan=False)]


@register
class SubtitleConverter(Converter):
    r"""Convert between subtitle formats.

    Timings carry over to the millisecond (ASS and SSA store hundredths). The same format as target
    keeps the text of every subtitle as it is, and WebVTT also its header, notes, styles, regions,
    cue names and cue settings. Another format as target keeps bold, italic and underline, and
    strikeout where it has one, but drops colours, fonts and positions; only SubStation blocks
    such as `{\an8}` in srt text carry over to ass and ssa. A cue whose timings cannot be read is
    left out, as in a browser, but vtt to vtt keeps it as it is. The output is always UTF-8.
    """

    name = "subtitles"
    sources = _FORMATS
    targets = _FORMATS
    requires = (Module("pysubs2", extra="subtitles"),)

    encoding: TextCodec = "utf-8"
    """Encoding of input without a byte-order mark, such as cp1251 for old Cyrillic files."""
    fps: FrameRate | None = None
    """MicroDVD frame rate. Needed for sub output, and for sub input that does not state it."""
    shift: FiniteFloat = 0.0
    """Seconds to move every subtitle by; negative is earlier."""

    @field_validator("fps")
    @classmethod
    def _fps_for_microdvd(cls, value: float | None, info: ValidationInfo) -> float | None:
        """Require fps for sub output, and reject it where no sub file is involved.

        Everything passes when the source or target is not in the context.
        """
        context = info.context or {}
        source, target = context.get("source"), context.get("target")
        if source is None or target is None:
            return value
        if value is not None and "sub" not in (source, target):
            raise ValueError("fps only applies to MicroDVD (sub) input or output")
        if value is None and target == "sub" and source != "sub":
            raise ValueError("fps is needed for MicroDVD (sub) output")
        return value

    @override
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        text = self._decode(src.read_bytes())
        if source in _SUBSTATION and target in _SUBSTATION:
            subs = _read_substation(text, source)
            self._shift_substation(subs)
            self.report_progress(0.5, "write")
            result = subs.to_string(target)
        else:
            items, rate = self._read(text, source, target)
            items = self._shift(items, inline=source == target == "vtt")
            self.report_progress(0.5, "write")
            result = _write(items, target, rate)
        out = work_dir / f"{src.stem}.{target}"
        out.write_bytes(result.encode("utf-8"))  # bytes: no newline translation on Windows
        return ConverterOutput(files=[out])

    def _decode(self, data: bytes) -> str:
        """Decode by byte-order mark, or with the `encoding` option when there is none.

        Line ends become LF, the only one the parsers split on.
        """
        encoding = text_encoding(data)
        if encoding == "utf-8-sig" and not data.startswith(codecs.BOM_UTF8):
            encoding = self.encoding
        try:
            return data.decode(encoding).replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError:
            message = (
                f"The file is not valid {encoding} text; set the encoding option, such as cp1251."
            )
            error = _option_error("encoding", message)
        raise error

    def _read(
        self, text: str, source: str, target: str
    ) -> tuple[Sequence[_Cue | str], float | None]:
        """Read the cues, and the frame rate for sub output.

        Another format as target gets only the cues, sorted by start, with their text in its
        markup. SubStation text is turned while it is read, as it needs the styles of its file.
        """
        rate = self.fps
        if source == "sub":
            items, rate = self._read_sub(text)
        elif source in _SUBSTATION:
            items = _substation_cues(text, source, target)
        else:
            items = _read_srt(text) if source == "srt" else _read_vtt(text)
        if not any(isinstance(item, _Cue) for item in items):
            raise InvalidInputError("The file holds no subtitles.")
        if source == target:
            return items, rate
        cues = sorted((item for item in items if isinstance(item, _Cue)), key=attrgetter("start"))
        if source not in _SUBSTATION:
            for cue in cues:
                cue.text = _render(_PIECES[source](cue.text), target)
        return cues, rate

    def _read_sub(self, text: str) -> tuple[list[_Cue], float | None]:
        """Read MicroDVD, which counts frames, at the rate the file states or else at `fps`.

        The rate for sub output is `fps` when it is set, else the one the file states.
        """
        lines = [
            found.groups() for line in text.split("\n") if (found := _SUB_LINE.fullmatch(line))
        ]
        stated = _stated_rate(*lines[0]) if lines else None
        if stated is not None:
            del lines[0]
        rate = stated or self.fps
        if not lines:
            return [], rate
        if rate is None:
            raise _option_error("fps", "The file does not state its frame rate; set fps.")
        frame = 1000 / rate
        cues = [
            _Cue(round(int(start) * frame), round(int(end) * frame), body)
            for start, end, body in lines
        ]
        return cues, self.fps or stated

    def _shift(self, items: Sequence[_Cue | str], *, inline: bool) -> list[_Cue | str]:
        """Move every cue; drop those that end up before the start, clip the rest to it.

        `inline` moves the timestamps inside WebVTT text too, such as `<00:03.500>`.
        """
        delta = round(self.shift * 1000)
        if not delta:
            return list(items)
        kept: list[_Cue | str] = []
        for item in items:
            if isinstance(item, _Cue):
                if item.end + delta <= 0:
                    continue
                item.start, item.end = max(item.start + delta, 0), item.end + delta
                if inline:
                    item.text = _shift_inline_timestamps(item.text, delta)
            kept.append(item)
        if not any(isinstance(item, _Cue) for item in kept):
            raise _option_error("shift", _SHIFT_ERROR)
        return kept

    def _shift_substation(self, subs: SSAFile) -> None:
        """Move every subtitle as `_shift` does, in a file read by pysubs2."""
        if delta := round(self.shift * 1000):
            subs.shift(ms=delta)
            subs.events = [event for event in subs if event.end > 0]
            for event in subs:
                event.start = max(event.start, 0)
            if not any(event.is_text for event in subs):
                raise _option_error("shift", _SHIFT_ERROR)


def _read_substation(text: str, source: str) -> SSAFile:
    import pysubs2

    try:
        subs = pysubs2.SSAFile.from_string(text, format_=source)
    except pysubs2.Pysubs2Error, ValueError:  # bad timestamps raise a plain ValueError
        raise InvalidInputError(f"Cannot read this {source} file.") from None
    if not any(event.is_text for event in subs):
        raise InvalidInputError("The file holds no subtitles.")
    return subs


def _substation_cues(text: str, source: str, target: str) -> list[_Cue]:
    """Read ass or ssa, with the text in the markup of `target`, which is not SubStation."""
    subs = _read_substation(text, source)
    styles = {name: _style_flags(style) for name, style in subs.styles.items()}
    return [
        _Cue(
            event.start,
            event.end,
            _render(_ssa_pieces(event.text), target, styles.get(event.style, _PLAIN), styles),
        )
        for event in subs
        if event.is_text
    ]


def _style_flags(style: SSAStyle) -> frozenset[str]:
    on = (style.bold, style.italic, style.underline, style.strikeout)
    return frozenset(letter for letter, flag in zip("bius", on, strict=True) if flag)


def _read_srt(text: str) -> list[_Cue]:
    """Read SRT cue by cue; a cue whose timing line cannot be read is left out with its text."""
    found = list(_SRT_CUE.finditer(text))
    if not found:
        return []
    ends = [*(timing.start() for timing in found[1:]), len(text)]
    cues: list[_Cue] = []
    for timing, end in zip(found, ends, strict=True):
        body = _SRT_GAP.split(text[timing.end() : end], maxsplit=1)[0]
        start_ms, end_ms = _ms(*timing.group(1, 2, 3, 4)), _ms(*timing.group(5, 6, 7, 8))
        cues.append(_Cue(start_ms, end_ms, _lines(body)))
    return cues


def _read_vtt(text: str) -> list[_Cue | str]:
    """Read WebVTT block by block, as a browser does.

    A line with an arrow starts a cue even without a blank line before it, unless it is the second
    line of a block and follows the cue name. Blocks that are not cues, and cues whose timings
    cannot be read, stay text.
    """
    items: list[_Cue | str] = []
    blocks = (list(lines) for filled, lines in groupby(text.split("\n"), key=_filled) if filled)
    for number, block in enumerate(blocks):
        part: list[str] = []
        for line in block:
            named = number > 0 and len(part) == 1 and "-->" not in part[0]
            if "-->" in line and part and not named:
                items.append(_vtt_item(part))
                part = []
            part.append(line)
        items.append(_vtt_item(part))
    return items


def _filled(line: str) -> bool:
    return bool(line.strip(" \t"))


def _vtt_item(lines: list[str]) -> _Cue | str:
    """The cue in the lines of a block, or the block as it is when it is not a cue."""
    at = 1 if len(lines) > 1 and "-->" in lines[1] and "-->" not in lines[0] else 0
    timing = _VTT_TIMING.fullmatch(lines[at])
    if timing is None:
        return "\n".join(lines)
    return _Cue(
        _ms(*timing.group(1, 2, 3, 4)),
        _ms(*timing.group(5, 6, 7, 8)),
        "\n".join(lines[at + 1 :]),
        identifier=lines[0] if at else "",
        settings=timing["settings"],
    )


def _ms(hours: str | None, minutes: str, seconds: str, fraction: str | None) -> int:
    whole = (int(hours or 0) * 60 + int(minutes)) * 60 + int(seconds)
    return whole * 1000 + int((fraction or "").ljust(3, "0"))


def _timestamp(ms: int, separator: str) -> str:
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    seconds, ms = divmod(ms, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02}{separator}{ms:03}"


def _timing(cue: _Cue, separator: str) -> str:
    return f"{_timestamp(cue.start, separator)} --> {_timestamp(cue.end, separator)}"


def _shift_inline_timestamps(text: str, delta: int) -> str:
    """Move the inline timestamps of WebVTT text by `delta` ms, but not before 0."""
    return _VTT_TIMESTAMP.sub(
        lambda tag: f"<{_timestamp(max(_ms(*tag.groups()) + delta, 0), '.')}>", text
    )


def _stated_rate(start: str, end: str, text: str) -> float | None:
    """The frame rate a MicroDVD file states on its first line, such as `{1}{1}23.976`."""
    if int(start) != 1 or int(end) != 1:
        return None
    try:
        rate = float(text)
    except ValueError:
        return None
    return rate if 0 < rate < math.inf else None


def _srt_pieces(text: str) -> Iterator[_Piece]:
    r"""Read SRT text: `<b>`, `<i>`, `<u>` and `<s>`, SubStation blocks, and `\N`, `\n` and `\h`.

    Other tags, such as `<font>`, are left out.
    """
    for found in _SRT_MARKUP.finditer(text):
        closing, name, tags, escape = found.groups()
        if name is not None:
            letter = name.lower()
            if letter in {"b", "i", "u", "s"}:
                yield _Override(f"\\{letter}{0 if closing else 1}")
        elif tags is not None:
            yield _Override(tags)
        elif escape is not None:
            yield "\xa0" if escape == "h" else "\n"
        else:
            yield found[0]


def _vtt_pieces(text: str) -> Iterator[_Piece]:
    """Read WebVTT text: `<b>`, `<i>` and `<u>` and character references; other tags go."""
    for found in _VTT_MARKUP.finditer(text):
        closing, name = found.groups()
        if name is None:
            yield html.unescape(found[0])
        elif name in {"b", "i", "u"}:
            yield _Override(f"\\{name}{0 if closing else 1}")


def _ssa_pieces(text: str) -> Iterator[_Piece]:
    r"""Read SubStation text: override blocks, `\N`, `\n` and `\h`, and the braces `\{` and `\}`."""
    for found in _SSA_MARKUP.finditer(text):
        escape, tags = found.groups()
        if escape is not None:
            yield {"N": "\n", "n": "\n", "h": "\xa0"}.get(escape, escape)
        elif tags is not None:
            yield _Override(tags)
        else:
            yield found[0]


def _sub_pieces(text: str) -> Iterator[_Piece]:
    """Read MicroDVD text: `|` breaks the line, `{y:i}` styles its line and `{Y:i}` the rest.

    Other codes, such as colours, are left out wherever they are, as VLC does.
    """
    persistent = ""
    for number, line in enumerate(text.split("|")):
        if number:
            yield "\n"
        letters = persistent
        for code, value in _SUB_CODE.findall(line):
            if code in {"y", "Y"}:
                letters = "".join(letter for letter in "bius" if letter in value)
                if code == "Y":
                    persistent = letters
        yield from _styled(_SUB_CODE.sub("", line), letters)


_PIECES = {"srt": _srt_pieces, "vtt": _vtt_pieces, "sub": _sub_pieces}


def _styled(text: str, letters: str) -> Iterator[_Piece]:
    if letters:
        yield _Override("".join(f"\\{letter}1" for letter in letters))
    yield text
    if letters:
        yield _Override("".join(f"\\{letter}0" for letter in letters))


def _render(
    pieces: Iterable[_Piece],
    target: str,
    base: frozenset[str] = _PLAIN,
    styles: Mapping[str, frozenset[str]] | None = None,
) -> str:
    r"""The text in the markup of `target`.

    `base` holds the styles the text starts with and `\r` goes back to, and `styles` those of the
    named styles `\rName` switches to.
    """
    if target in _SUBSTATION:
        return "".join(
            f"{{{piece.tags}}}" if isinstance(piece, _Override) else _ssa_escape(piece)
            for piece in pieces
        )
    runs = _runs(pieces, base, styles or {})
    if target == "sub":
        return _sub_text(runs)
    return _lines(_html(runs, "bius" if target == "srt" else "biu", escape=target == "vtt"))


def _ssa_escape(text: str) -> str:
    return text.replace("{", "\\{").replace("\n", "\\N").replace("\xa0", "\\h")


def _runs(
    pieces: Iterable[_Piece], base: frozenset[str], styles: Mapping[str, frozenset[str]]
) -> Iterator[_Run]:
    """The text of `pieces` with the styles their override blocks give it."""
    style = flags = base
    for piece in pieces:
        if isinstance(piece, _Override):
            for letter, value, name in _STYLE_TAG.findall(piece.tags):
                if letter:
                    flags = _switch(flags, letter, value, style)
                else:
                    style = flags = styles.get(name.strip(), base)
        elif piece:
            yield piece, flags


def _switch(
    flags: frozenset[str], letter: str, value: str, style: frozenset[str]
) -> frozenset[str]:
    """`flags` after a bold, italic, underline or strikeout tag; other values reset to `style`."""
    number = int(value or -1)
    if number in {0, 1}:
        on = bool(number)
    elif letter == "b" and number >= _THINNEST:
        on = number >= _BOLD
    else:
        on = letter in style
    return flags | {letter} if on else flags - {letter}


def _html(runs: Iterable[_Run], letters: str, *, escape: bool) -> str:
    """HTML-like markup with a tag for each of `letters` the text has, properly nested."""
    out: list[str] = []
    opened: list[str] = []
    for text, flags in runs:
        keep = next((n for n, letter in enumerate(opened) if letter not in flags), len(opened))
        out.extend(f"</{letter}>" for letter in reversed(opened[keep:]))
        del opened[keep:]
        opening = [letter for letter in letters if letter in flags and letter not in opened]
        out.extend(f"<{letter}>" for letter in opening)
        opened += opening
        out.append(html.escape(text, quote=False) if escape else text)
    out.extend(f"</{letter}>" for letter in reversed(opened))
    return "".join(out)


def _lines(text: str) -> str:
    """The text without blank lines, which would end a cue."""
    return "\n".join(line for line in text.split("\n") if line.strip(" \t"))


def _sub_text(runs: Iterable[_Run]) -> str:
    """MicroDVD text: the lines joined by `|`, each with a code for the styles all its text has."""
    lines: list[list[_Run]] = [[]]
    for text, flags in runs:
        first, *rest = text.split("\n")
        lines[-1].append((first, flags))
        lines.extend([(line, flags)] for line in rest)
    return "|".join(_sub_line(line) for line in lines if "".join(part for part, _ in line).strip())


def _sub_line(runs: list[_Run]) -> str:
    shown = [flags for part, flags in runs if part.strip()]
    common = shown[0].intersection(*shown[1:]) if shown else _PLAIN
    letters = "".join(letter for letter in "ibus" if letter in common)  # VLC reads only the first
    text = "".join(part for part, _ in runs)
    return f"{{y:{letters}}}{text}" if letters else text


def _write(items: Sequence[_Cue | str], target: str, rate: float | None) -> str:
    """The file in `target`; only vtt keeps blocks besides the cues."""
    if target == "vtt":
        blocks = [item if isinstance(item, str) else _vtt_cue(item) for item in items]
        if not blocks[0].startswith("WEBVTT"):
            blocks.insert(0, "WEBVTT")
        return "\n\n".join(blocks) + "\n"
    cues = [item for item in items if isinstance(item, _Cue)]
    if target == "srt":
        return "".join(
            f"{_block(str(number), _timing(cue, ','), cue.text)}\n\n"
            for number, cue in enumerate(cues, 1)
        )
    if target == "sub":
        return _write_sub(cues, rate)
    return _write_substation(cues, target)


def _vtt_cue(cue: _Cue) -> str:
    return _block(cue.identifier, _timing(cue, ".") + cue.settings, cue.text)


def _block(*lines: str) -> str:
    return "\n".join(line for line in lines if line)


def _write_sub(cues: Sequence[_Cue], rate: float | None) -> str:
    if rate is None:  # only without the validation context, which asks for fps
        raise _option_error("fps", "fps is needed for MicroDVD (sub) output")
    frames = (
        f"{{{round(cue.start * rate / 1000)}}}{{{round(cue.end * rate / 1000)}}}{cue.text}"
        for cue in cues
    )
    return "\n".join([f"{{1}}{{1}}{rate}", *frames]) + "\n"


def _write_substation(cues: Sequence[_Cue], target: str) -> str:
    import pysubs2

    subs = pysubs2.SSAFile()
    subs.events = [pysubs2.SSAEvent(start=cue.start, end=cue.end, text=cue.text) for cue in cues]
    return subs.to_string(target)


def _option_error(name: str, message: str) -> InvalidOptionsError:
    return InvalidOptionsError(
        message, errors=[ErrorDetail(loc=(name,), msg=message, type="value_error")]
    )
