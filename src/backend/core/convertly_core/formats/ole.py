"""OLE2 Compound File Binary parser for stream name inspection (pure standard library)."""

import struct
from typing import TYPE_CHECKING, BinaryIO

if TYPE_CHECKING:
    from pathlib import Path

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_HEADER_SIZE = 512
_DIR_ENTRY_SIZE = 128
_MAX_REG_SECT = 0xFFFFFFFA
_MIN_NAME_LEN = 2
_MAX_NAME_LEN = 64
_MAX_DIR_BYTES = 4 * 1024 * 1024  # 4 MiB


def _read_fat(
    f: BinaryIO, difat: list[int], num_sectors: int, shift: int, sector_size: int
) -> list[int] | None:
    fat: list[int] = []
    for count, sid in enumerate(difat):
        if sid >= _MAX_REG_SECT or count >= num_sectors:
            break
        f.seek((sid + 1) << shift)
        data = f.read(sector_size)
        if len(data) < sector_size:
            return None
        fat.extend(struct.unpack(f"<{sector_size // 4}I", data))
    return fat


def _parse_entry_name(entry: bytes) -> str | None:
    if len(entry) < _DIR_ENTRY_SIZE or entry[0x42] == 0:
        return None
    name_len = struct.unpack_from("<H", entry, 0x40)[0]
    if _MIN_NAME_LEN <= name_len <= _MAX_NAME_LEN:
        raw = entry[: name_len - 2]
        name = raw.decode("utf-16le", errors="replace").rstrip("\x00")
        return name or None
    return None


def _read_directory_names(
    f: BinaryIO, first_sector: int, fat: list[int], shift: int, sector_size: int
) -> list[str]:
    names: list[str] = []
    curr = first_sector
    visited: set[int] = set()
    total_bytes = 0

    while curr < _MAX_REG_SECT and curr not in visited and total_bytes < _MAX_DIR_BYTES:
        visited.add(curr)
        f.seek((curr + 1) << shift)
        data = f.read(sector_size)
        if len(data) < sector_size:
            break
        total_bytes += len(data)
        for offset in range(0, len(data), _DIR_ENTRY_SIZE):
            name = _parse_entry_name(data[offset : offset + _DIR_ENTRY_SIZE])
            if name is not None:
                names.append(name)
        if curr >= len(fat):
            break
        curr = fat[curr]

    return names


def stream_names(path: Path) -> list[str] | None:
    """Return stream and storage entry names from an OLE2 compound file.

    Returns None if the file is not a valid OLE2 file or cannot be parsed.
    """
    try:
        with path.open("rb") as f:
            header = f.read(_HEADER_SIZE)
            if len(header) < _HEADER_SIZE or not header.startswith(_OLE_MAGIC):
                return None

            shift = struct.unpack_from("<H", header, 0x1E)[0]
            if shift not in (9, 12):
                return None
            sector_size = 1 << shift

            num_fat = struct.unpack_from("<I", header, 0x2C)[0]
            first_dir = struct.unpack_from("<I", header, 0x30)[0]
            difat_bytes = header[0x4C : 0x4C + 109 * 4]
            difat = list(struct.unpack(f"<{len(difat_bytes) // 4}I", difat_bytes))

            fat = _read_fat(f, difat, num_fat, shift, sector_size)
            if fat is None:
                return None

            return _read_directory_names(f, first_dir, fat, shift, sector_size)
    except struct.error, IndexError, OSError, ValueError:
        return None
