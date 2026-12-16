"""Zip test fixture builders for the unpack task tests (a copy of core/tests/engine/zips.py)."""

import io
import struct
import zipfile


def make_zip(entries: list[tuple[str, bytes]]) -> bytes:
    """Create a zip archive containing the given (name, content) entries."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buf.getvalue()


def raw_name_zip(name: bytes, content: bytes = b"content") -> bytes:
    """Create a zip archive with raw un-sanitized filename bytes in headers."""
    buf = io.BytesIO()
    placeholder = b"P" * len(name)
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(placeholder.decode("latin1"), content)
    data = bytearray(buf.getvalue())
    return bytes(data.replace(placeholder, name))


def symlink_zip() -> bytes:
    """Create a zip archive containing a symlink entry."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("link.txt")
        info.create_system = 3  # UNIX
        info.external_attr = 0o120777 << 16  # S_IFLNK
        zf.writestr(info, "target.txt")
    return buf.getvalue()


def encrypted_flag_zip() -> bytes:
    """Create a zip archive with an encrypted flag set on a stored entry."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("secret.txt", b"secret content")
    data = bytearray(buf.getvalue())
    loc_idx = data.find(b"PK\x03\x04")
    if loc_idx != -1:
        flags = struct.unpack_from("<H", data, loc_idx + 6)[0]
        struct.pack_into("<H", data, loc_idx + 6, flags | 0x1)
    cd_idx = data.find(b"PK\x01\x02")
    if cd_idx != -1:
        flags = struct.unpack_from("<H", data, cd_idx + 8)[0]
        struct.pack_into("<H", data, cd_idx + 8, flags | 0x1)
    return bytes(data)


def lying_size_zip(before: list[tuple[str, bytes]] | None = None) -> bytes:
    """Create a zip archive whose last entry's central-directory file_size is below its real size.

    `before` lists honest entries stored ahead of the lying one.
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in before or []:
            zf.writestr(name, content)
        zf.writestr("lying.txt", b"A" * 1024)
    data = bytearray(buf.getvalue())
    cd_sig = b"PK\x01\x02"
    cd_idx = data.rfind(cd_sig)
    if cd_idx != -1:
        # Central directory header uncompressed size is at offset 24
        struct.pack_into("<I", data, cd_idx + 24, 10)
    return bytes(data)


def ratio_bomb_zip(size: int = 8 << 20) -> bytes:
    """Create a zip bomb with zeros compressed with DEFLATE."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("bomb.bin", b"\x00" * size)
    return buf.getvalue()
