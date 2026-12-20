"""Subtitle conversion with pysubs2."""

import codecs
import html
import re
from typing import TYPE_CHECKING, Annotated, override

from pydantic import AfterValidator, Field, FiniteFloat, ValidationInfo, field_validator

from convertly_core.errors import ErrorDetail, InvalidInputError, InvalidOptionsError
from convertly_core.formats.detection import text_encoding
from convertly_core.framework import Module, register
from convertly_core.framework.converter import Converter
from convertly_core.framework.models import ConverterOutput

if TYPE_CHECKING:
    from pathlib import Path

    from pysubs2 import SSAFile

_PYSUBS2_FORMATS = {"srt": "srt", "vtt": "vtt", "ass": "ass", "ssa": "ssa", "sub": "microdvd"}
_HTML_FORMATS = frozenset({"srt", "vtt"})
"""Formats with HTML-like cue markup, which pysubs2 maps to SubStation tags and back, keeping
only italic, underline and strikeout."""
_VTT_TAG = re.compile(r"<(/?)([^\s./<>]*+)[^<>]*+>")
"""A WebVTT tag such as `<i>`, `</c>`, `<v Bob>` or the inline timestamp `<00:03.500>`.

Possessive and without `<` inside, so text full of unclosed `<` takes linear time."""
_VTT_TIMESTAMP = re.compile(r"<(\d+:)?([0-5]\d):([0-5]\d)\.(\d{3})>")
"""A WebVTT inline timestamp such as `<00:03.500>`, in the form a browser reads."""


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
    """Convert between subtitle formats with pysubs2.

    Timings carry over to the millisecond (ASS and SSA store hundredths). The same format as
    target keeps the text of every subtitle as it is. Going from another format to srt or vtt
    keeps italic, underline and strikeout but drops bold, colours, styles and positions. WebVTT
    cue settings, cue names, notes and style blocks are not kept, and a cue whose timings cannot
    be read is left out, as in a browser. The output is always UTF-8.
    """

    name = "subtitles"
    sources = frozenset(_PYSUBS2_FORMATS)
    targets = frozenset(_PYSUBS2_FORMATS)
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
        # Shifting or re-encoding must not touch the text, so its markup passes through as is;
        # only the timestamps inside WebVTT text move with a shift.
        keep_markup = source == target and source in _HTML_FORMATS
        subs = self._read(self._decode(src.read_bytes()), source, keep_markup=keep_markup)
        if self.shift:
            self._shift(subs, inline=keep_markup and source == "vtt")

        self.report_progress(0.5, "write")
        if target == "sub" and self.fps is not None:
            text = subs.to_string(_PYSUBS2_FORMATS[target], fps=self.fps)
        elif keep_markup:
            text = subs.to_string(target, keep_ssa_tags=True)
        else:
            if target == "vtt":
                for event in subs:
                    event.text = html.escape(event.text, quote=False)
            text = subs.to_string(_PYSUBS2_FORMATS[target])
        out = work_dir / f"{src.stem}.{target}"
        out.write_bytes(text.encode("utf-8"))  # bytes: no newline translation on Windows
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

    def _read(self, text: str, source: str, *, keep_markup: bool) -> SSAFile:
        import pysubs2

        try:
            subs = _parse(text, source, keep_markup=keep_markup)
        except pysubs2.UnknownFPSError:  # a sub file that does not state its frame rate
            if self.fps is None:
                raise _option_error(
                    "fps", "The file does not state its frame rate; set fps."
                ) from None
            subs = _parse(text, source, fps=self.fps)
        if not any(event.is_text for event in subs):
            raise InvalidInputError("The file holds no subtitles.")
        return subs

    def _shift(self, subs: SSAFile, *, inline: bool) -> None:
        """Move every subtitle; drop those that end up before the start, clip the rest to it.

        `inline` moves the timestamps inside WebVTT text too, such as `<00:03.500>`.
        """
        delta = round(self.shift * 1000)
        subs.shift(ms=delta)
        subs.events = [event for event in subs if event.end > 0]
        for event in subs:
            event.start = max(event.start, 0)
            if inline:
                event.text = _shift_inline_timestamps(event.text, delta)
        if not any(event.is_text for event in subs):
            raise _option_error("shift", "The shift moves every subtitle before the start.")


def _parse(
    text: str, source: str, fps: float | None = None, *, keep_markup: bool = False
) -> SSAFile:
    """Read with pysubs2.

    `fps` is for sub files only; without it, the file must state it. `keep_markup` leaves the
    tags of srt and vtt text as they are, for writing back to the same format.
    """
    import pysubs2

    try:
        if source == "sub":
            return pysubs2.SSAFile.from_string(text, format_="microdvd", fps=fps)
        if source == "vtt":
            return _parse_webvtt(text, keep_markup=keep_markup)
        if keep_markup:
            return pysubs2.SSAFile.from_string(text, format_=source, keep_html_tags=True)
        return pysubs2.SSAFile.from_string(text, format_=_PYSUBS2_FORMATS[source])
    except pysubs2.UnknownFPSError:
        raise
    except pysubs2.Pysubs2Error, ValueError:  # bad timestamps raise a plain ValueError
        raise InvalidInputError(f"Cannot read this {source} file.") from None


def _parse_webvtt(text: str, *, keep_markup: bool) -> SSAFile:
    """Read WebVTT cue by cue: only the timing line of each cue and the text under it.

    As in a browser, every line with `-->` starts a cue, even without a blank line before it, and
    a cue whose timings cannot be read is left out. pysubs2 reads WebVTT as SRT, so a cue name or
    NOTE block ends up in the text of the cue before, and a line with two inline timestamps reads
    as a new cue.
    """
    import pysubs2
    from pysubs2.formats import WebVTTFormat

    subs = pysubs2.SSAFile()
    for block in re.split(r"\n[ \t]*\n", text):
        # Anchored, so a long line is scanned once. Lines before the first timing line are the
        # header, a NOTE, STYLE or REGION block, or the cue name.
        parts = re.split(r"^(.*-->.*)$", block, flags=re.MULTILINE)
        for timing, body in zip(parts[1::2], parts[2::2], strict=True):
            timestamps = WebVTTFormat.TIMESTAMP.findall(timing)
            try:
                start, end = map(WebVTTFormat.timestamp_to_ms, timestamps)
            except ValueError:  # not two timestamps it can read, so a browser skips the cue too
                continue
            cue = body.strip()
            if not keep_markup:
                cue = html.unescape(_VTT_TAG.sub(_ssa_tag, cue))
            subs.append(pysubs2.SSAEvent(start=start, end=end, text=cue.replace("\n", "\\N")))
    return subs


def _ssa_tag(tag: re.Match[str]) -> str:
    """The SubStation tag for a WebVTT `<i>`, `<b>`, `<u>` or `<s>` (classes allowed), or nothing."""
    closing, name = tag.groups()
    return f"{{\\{name}{0 if closing else 1}}}" if name in {"i", "b", "u", "s"} else ""


def _shift_inline_timestamps(text: str, delta: int) -> str:
    """Move the inline timestamps of WebVTT text by `delta` ms, but not before 0."""
    from pysubs2.formats import WebVTTFormat

    def shifted(tag: re.Match[str]) -> str:
        ms = WebVTTFormat.timestamp_to_ms(tag.groups()) + delta
        return f"<{WebVTTFormat.ms_to_timestamp(max(ms, 0))}>"

    return _VTT_TIMESTAMP.sub(shifted, text)


def _option_error(name: str, message: str) -> InvalidOptionsError:
    return InvalidOptionsError(
        message, errors=[ErrorDetail(loc=(name,), msg=message, type="value_error")]
    )
