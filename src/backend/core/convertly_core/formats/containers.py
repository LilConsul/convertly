"""Looking inside media containers, for formats that differ only in what the container holds.

The files are untrusted: every walk is bounded, and a damaged file gives "nothing found".
"""

from typing import TYPE_CHECKING, BinaryIO, Final

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_MAX_ELEMENTS: Final = 1000  # a real file has a few dozen before the part we look for

_ID3_HEADER: Final = 10
_ID3_FOOTER_FLAG: Final = 0x10


def after_id3(head: bytes, path: Path, size: int = 4) -> bytes:
    """The first `size` bytes of a file after its ID3v2 tag, if it starts with one."""
    if not head.startswith(b"ID3") or len(head) < _ID3_HEADER:
        return head[:size]
    start = _ID3_HEADER * (2 if head[5] & _ID3_FOOTER_FLAG else 1)
    length = 0
    for byte in head[6:10]:  # 7 bits in each
        length = length << 7 | byte & 0x7F
    with path.open("rb") as fh:
        fh.seek(start + length)
        return fh.read(size)


# --- MP4: boxes of size (4 bytes), type (4) and content ---

_BOX_HEADER: Final = 8
_LONG_BOX_HEADER: Final = 16
_TO_CODEC: Final = (b"moov", b"trak", b"mdia", b"minf", b"stbl", b"stsd")


def mp4_codec(path: Path) -> bytes | None:
    """The codec of the first track of an MP4 file, such as ``b"mp4a"`` or ``b"alac"``."""
    with path.open("rb") as fh:
        start, end = 0, path.stat().st_size
        for kind in _TO_CODEC:
            found = _find_box(fh, kind, start, end)
            if found is None:
                return None
            start, end = found
        fh.seek(start)
        # version and flags (4), number of entries (4), then the first entry: size (4), type (4)
        return fh.read(16)[12:] or None


def _find_box(fh: BinaryIO, kind: bytes, start: int, end: int) -> tuple[int, int] | None:
    """Where the content of the first box `kind` between `start` and `end` begins and ends."""
    for _ in range(_MAX_ELEMENTS):
        fh.seek(start)
        header = fh.read(_LONG_BOX_HEADER)
        if start >= end or len(header) < _BOX_HEADER:
            return None
        size, used = int.from_bytes(header[:4], "big"), _BOX_HEADER
        if size == 0:  # up to the end of the file
            size = end - start
        elif size == 1:
            size, used = int.from_bytes(header[8:16], "big"), _LONG_BOX_HEADER
        if size < used:
            return None
        if header[4:8] == kind:
            return start + used, min(start + size, end)
        start += size
    return None


# --- Matroska: EBML elements of ID, size and content, both numbers of variable length ---

_SEGMENT: Final = 0x18538067
_CLUSTER: Final = 0x1F43B675  # the media itself; the tracks come before it
_TRACKS: Final = 0x1654AE6B
_TRACK_ENTRY: Final = 0xAE
_TRACK_TYPE: Final = 0x83
_VIDEO_TRACK: Final = 1
_AUDIO_TRACK: Final = 2


def matroska_is_audio(path: Path) -> bool:
    """Whether a Matroska file has sound and no video."""
    with path.open("rb") as fh:
        types = set(_track_types(fh, path.stat().st_size))
    return _AUDIO_TRACK in types and _VIDEO_TRACK not in types


def _track_types(fh: BinaryIO, size: int) -> Iterator[int]:
    for segment, start, end in _elements(fh, 0, size):
        if segment != _SEGMENT:
            continue
        for child, child_start, child_end in _elements(fh, start, end):
            if child == _CLUSTER:
                return
            if child == _TRACKS:
                for entry, entry_start, entry_end in _elements(fh, child_start, child_end):
                    if entry == _TRACK_ENTRY:
                        yield from _types_in(fh, entry_start, entry_end)
                return


def _types_in(fh: BinaryIO, start: int, end: int) -> Iterator[int]:
    for field, field_start, field_end in _elements(fh, start, end):
        if field == _TRACK_TYPE:
            fh.seek(field_start)
            yield int.from_bytes(fh.read(min(field_end - field_start, 8)), "big")


def _elements(fh: BinaryIO, start: int, end: int) -> Iterator[tuple[int, int, int]]:
    """The elements between `start` and `end`: ID, and where the content begins and ends."""
    for _ in range(_MAX_ELEMENTS):
        if start >= end:
            return
        fh.seek(start)
        element = _number(fh, keep_marker=True)
        size = _number(fh, keep_marker=False)
        if element is None or size is None:
            return
        content = fh.tell()
        start = end if size < 0 else min(content + size, end)
        yield element, content, start


def _number(fh: BinaryIO, *, keep_marker: bool) -> int | None:
    """The next EBML number; -1 for an unknown size, None when there is none."""
    first = fh.read(1)
    if not first or first[0] == 0:
        return None
    length = 9 - first[0].bit_length()  # as many bytes as the first has leading zeros, plus one
    raw = first + fh.read(length - 1)
    if len(raw) < length:
        return None
    value = int.from_bytes(raw, "big")
    if keep_marker:
        return value
    mask = (1 << (7 * length)) - 1
    return -1 if value & mask == mask else value & mask


# --- ASF (wma, wmv): objects of GUID (16 bytes), size (8, little-endian) and content ---

_ASF_OBJECT_HEADER: Final = 24
_ASF_FIRST_OBJECT: Final = 30  # the header object also counts its children
_ASF_STREAM: Final = bytes.fromhex("9107DCB7B7A9CF118EE600C00C205365")
_ASF_AUDIO: Final = bytes.fromhex("409E69F84D5BCF11A8FD00805F5C442B")
_ASF_VIDEO: Final = bytes.fromhex("C0EF19BC4D5BCF11A8FD00805F5C442B")


def asf_is_audio(path: Path) -> bool:
    """Whether an ASF file has sound and no video."""
    kinds: set[bytes] = set()
    with path.open("rb") as fh:
        end = int.from_bytes(fh.read(_ASF_OBJECT_HEADER)[16:], "little")
        start = _ASF_FIRST_OBJECT
        for _ in range(_MAX_ELEMENTS):
            fh.seek(start)
            data = fh.read(_ASF_OBJECT_HEADER + 16)
            size = int.from_bytes(data[16:_ASF_OBJECT_HEADER], "little")
            if size < _ASF_OBJECT_HEADER or start + size > end:
                break
            if data.startswith(_ASF_STREAM):
                kinds.add(data[_ASF_OBJECT_HEADER:])
            start += size
    return _ASF_AUDIO in kinds and _ASF_VIDEO not in kinds
