"""Tests for convertly_core.engine.zip_input."""

import io
import struct
import zipfile
from typing import TYPE_CHECKING

import pytest

from convertly_core.engine.zip_input import (
    ZipEntry,
    extract_entry,
    list_entries,
    open_zip,
)
from convertly_core.errors import InvalidInputError, ZipTooLargeError, ZipUnsafeError
from core.tests.engine.zips import (
    encrypted_flag_zip,
    lying_size_zip,
    make_zip,
    ratio_bomb_zip,
    raw_name_zip,
    symlink_zip,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    "path",
    [
        "../x.png",
        "/etc/x",
        "C:/x.png",
        "a/../../x",
    ],
)
def test_zip_slip_paths_are_unsafe(path: str) -> None:
    data = make_zip([(path, b"content")])
    zf = zipfile.ZipFile(io.BytesIO(data))
    with pytest.raises(ZipUnsafeError):
        list_entries(zf, targets=1, max_items=500, max_total=1 << 30, max_ratio=100)


def test_a_backslash_separates_folders_as_old_windows_tools_write_them() -> None:
    zf = zipfile.ZipFile(io.BytesIO(raw_name_zip(b"photos\\a.png")))

    listing = list_entries(zf, targets=1, max_items=500, max_total=1 << 30, max_ratio=100)

    assert [entry.path for entry in listing.entries] == ["photos/a.png"]


def test_a_parent_reference_written_with_backslashes_is_unsafe() -> None:
    zf = zipfile.ZipFile(io.BytesIO(raw_name_zip(b"a\\..\\..\\x")))

    with pytest.raises(ZipUnsafeError):
        list_entries(zf, targets=1, max_items=500, max_total=1 << 30, max_ratio=100)


def test_skipped_entries_count_against_the_items_limit() -> None:
    buf = io.BytesIO(make_zip([("a.txt", b"a")]))
    with zipfile.ZipFile(buf, "a") as zf:
        for n in range(5):
            link = zipfile.ZipInfo(f"link{n}")
            link.create_system = 3
            link.external_attr = 0o120777 << 16
            zf.writestr(link, "a.txt")

    zf = zipfile.ZipFile(io.BytesIO(buf.getvalue()))
    with pytest.raises(ZipTooLargeError):
        list_entries(zf, targets=1, max_items=5, max_total=1 << 30, max_ratio=100)


def test_nul_byte_in_zip_entry_name_is_unsafe() -> None:
    data = raw_name_zip(b"ok\x00/../x")
    zf = zipfile.ZipFile(io.BytesIO(data))
    with pytest.raises(ZipUnsafeError):
        list_entries(zf, targets=1, max_items=500, max_total=1 << 30, max_ratio=100)


def test_folders_are_dropped_and_symlinks_and_encrypted_entries_skipped() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        # Plain file
        zf.writestr("plain.txt", b"hello world")
        # Directory
        zf.writestr(zipfile.ZipInfo("photos/"), b"")
        # Symlink
        sym_info = zipfile.ZipInfo("link.txt")
        sym_info.create_system = 3
        sym_info.external_attr = 0o120777 << 16
        zf.writestr(sym_info, "plain.txt")
        # Encrypted entry placeholder
        zf.writestr("secret.txt", b"secret")

    data = bytearray(buf.getvalue())
    cd_sig = b"PK\x01\x02"
    offset = 0
    while True:
        cd_idx = data.find(cd_sig, offset)
        if cd_idx == -1:
            break
        fn_len = struct.unpack_from("<H", data, cd_idx + 28)[0]
        fn = data[cd_idx + 46 : cd_idx + 46 + fn_len]
        if fn == b"secret.txt":
            flags = struct.unpack_from("<H", data, cd_idx + 8)[0]
            struct.pack_into("<H", data, cd_idx + 8, flags | 0x1)
        offset = cd_idx + 4

    zf = zipfile.ZipFile(io.BytesIO(data))
    listing = list_entries(zf, targets=1, max_items=500, max_total=1 << 30, max_ratio=100)

    assert len(listing.entries) == 1
    assert listing.entries[0].path == "plain.txt"
    assert listing.entries[0].size == len(b"hello world")
    assert listing.entries[0].index == 0

    assert len(listing.skipped) == 2  # a folder is no file: dropped silently
    paths = {s[0] for s in listing.skipped}
    assert paths == {"link.txt", "secret.txt"}
    codes = {s[1] for s in listing.skipped}
    assert codes == {"skipped"}

    messages = {s[0]: s[2] for s in listing.skipped}
    assert "link" in messages["link.txt"].lower() or "symlink" in messages["link.txt"].lower()
    assert "encrypted" in messages["secret.txt"].lower()


def test_encrypted_fixture_is_skipped() -> None:
    data = encrypted_flag_zip()
    zf = zipfile.ZipFile(io.BytesIO(data))
    listing = list_entries(zf, targets=1, max_items=500, max_total=1 << 30, max_ratio=100)
    assert len(listing.entries) == 0
    assert len(listing.skipped) == 1
    assert listing.skipped[0][0] == "secret.txt"
    assert listing.skipped[0][1] == "skipped"
    assert "encrypted" in listing.skipped[0][2].lower()


def test_symlink_fixture_is_skipped() -> None:
    data = symlink_zip()
    zf = zipfile.ZipFile(io.BytesIO(data))
    listing = list_entries(zf, targets=1, max_items=500, max_total=1 << 30, max_ratio=100)
    assert len(listing.entries) == 0
    assert len(listing.skipped) == 1
    assert listing.skipped[0][0] == "link.txt"
    assert listing.skipped[0][1] == "skipped"


def test_junk_is_dropped_silently() -> None:
    data = make_zip(
        [
            ("photos/a.png", b"image-data"),
            ("__MACOSX/._a.png", b"junk"),
            (".DS_Store", b"junk"),
            ("x/Thumbs.db", b"junk"),
        ]
    )
    zf = zipfile.ZipFile(io.BytesIO(data))
    listing = list_entries(zf, targets=1, max_items=500, max_total=1 << 30, max_ratio=100)

    assert len(listing.entries) == 1
    assert listing.entries[0].path == "photos/a.png"
    assert len(listing.skipped) == 0


@pytest.mark.parametrize("name", [".", "./."])
def test_a_file_entry_naming_the_folder_itself_is_skipped(name: str) -> None:
    data = make_zip([(name, b"x"), ("a.png", b"image-data")])
    zf = zipfile.ZipFile(io.BytesIO(data))
    listing = list_entries(zf, targets=1, max_items=500, max_total=1 << 30, max_ratio=100)
    assert [e.path for e in listing.entries] == ["a.png"]
    assert [(s[0], s[1]) for s in listing.skipped] == [(".", "skipped")]
    assert listing.skipped[0][2] == f"{name} has no file name"


def test_a_non_utf8_name_flagged_utf8_is_invalid_input(tmp_path: Path) -> None:
    data = bytearray(raw_name_zip(b"\xff\xfe.png"))
    for signature, flag_offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        start = data.find(signature)
        flags = struct.unpack_from("<H", data, start + flag_offset)[0]
        struct.pack_into("<H", data, start + flag_offset, flags | 0x800)  # the UTF-8 flag
    path = tmp_path / "bad_name.zip"
    path.write_bytes(data)
    with pytest.raises(InvalidInputError) as excinfo:
        open_zip(path)
    assert isinstance(excinfo.value.__cause__, UnicodeDecodeError)
    assert str(excinfo.value) == "The archive has an entry name that is not valid UTF-8"


def test_ratio_bomb_is_too_large() -> None:
    data = ratio_bomb_zip(size=8 << 20)
    zf = zipfile.ZipFile(io.BytesIO(data))
    with pytest.raises(ZipTooLargeError):
        list_entries(zf, targets=1, max_items=500, max_total=1 << 30, max_ratio=100)


def test_small_compressible_entry_is_not_a_bomb() -> None:
    # 100 KB of zeros (< RATIO_MIN_SIZE = 1 MiB)
    data = make_zip([("blank.bin", b"\x00" * (100 * 1024))])
    zf = zipfile.ZipFile(io.BytesIO(data))
    listing = list_entries(zf, targets=1, max_items=500, max_total=1 << 30, max_ratio=100)
    assert len(listing.entries) == 1
    assert listing.entries[0].path == "blank.bin"


def test_entries_times_targets_over_max_items_is_too_large() -> None:
    data = make_zip(
        [
            ("1.txt", b"a"),
            ("2.txt", b"b"),
            ("3.txt", b"c"),
        ]
    )
    zf = zipfile.ZipFile(io.BytesIO(data))
    with pytest.raises(ZipTooLargeError):
        list_entries(zf, targets=2, max_items=5, max_total=1 << 30, max_ratio=100)


def test_declared_total_over_limit_is_too_large() -> None:
    data = make_zip(
        [
            ("1.txt", b"1234567890"),
            ("2.txt", b"1234567890"),
        ]
    )
    zf = zipfile.ZipFile(io.BytesIO(data))
    with pytest.raises(ZipTooLargeError):
        list_entries(zf, targets=1, max_items=500, max_total=15, max_ratio=100)


def test_lying_header_aborts_extraction(tmp_path: Path) -> None:
    data = lying_size_zip()
    zf = zipfile.ZipFile(io.BytesIO(data))
    listing = list_entries(zf, targets=1, max_items=500, max_total=1 << 30, max_ratio=100)
    dest = tmp_path / "extracted.txt"
    with pytest.raises(ZipTooLargeError):
        extract_entry(zf, listing.entries[0], dest, budget=1 << 30)
    assert not dest.exists()


def test_extract_budget_limit_aborts_extraction(tmp_path: Path) -> None:
    data = make_zip([("data.bin", b"0123456789")])
    zf = zipfile.ZipFile(io.BytesIO(data))
    listing = list_entries(zf, targets=1, max_items=500, max_total=1 << 30, max_ratio=100)
    dest = tmp_path / "budget_test.bin"
    with pytest.raises(ZipTooLargeError):
        extract_entry(zf, listing.entries[0], dest, budget=5)
    assert not dest.exists()


def test_extract_writes_the_bytes(tmp_path: Path) -> None:
    payload = b"Hello, convertly zip safety!"
    data = make_zip([("hello.txt", payload)])
    zf = zipfile.ZipFile(io.BytesIO(data))
    listing = list_entries(zf, targets=1, max_items=500, max_total=1 << 30, max_ratio=100)
    dest = tmp_path / "subdir" / "out.txt"
    written = extract_entry(zf, listing.entries[0], dest, budget=1 << 30)
    assert written == len(payload)
    assert dest.read_bytes() == payload


def test_corrupt_zip_is_invalid_input(tmp_path: Path) -> None:
    corrupt_file = tmp_path / "corrupt.zip"
    corrupt_file.write_bytes(b"PK\x03\x04truncated not a zip")
    with pytest.raises(InvalidInputError, match="The archive is not a valid zip file"):
        open_zip(corrupt_file)


def test_corrupt_entry_during_extraction_raises_invalid_input(tmp_path: Path) -> None:
    # A zip where the stream data is corrupted (bad CRC on read)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("test.txt", b"some long data that is deflated" * 10)
    raw = bytearray(buf.getvalue())
    # Corrupt some byte in the compressed payload (after local header)
    raw[40] = raw[40] ^ 0xFF
    zf = zipfile.ZipFile(io.BytesIO(raw))
    entry = ZipEntry(
        index=0,
        path="test.txt",
        size=len(b"some long data that is deflated" * 10),
        info=zf.infolist()[0],
    )
    dest = tmp_path / "corrupt_out.txt"
    with pytest.raises(InvalidInputError):
        extract_entry(zf, entry, dest, budget=1 << 30)
    assert not dest.exists()
