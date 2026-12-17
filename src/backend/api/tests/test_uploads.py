import pytest

from convertly_api.common.errors import (
    MalformedBodyHttpError,
    MissingFilePartHttpError,
)
from convertly_api.files.uploads import MultipartFileReader

BOUNDARY = "XyZ"


def body(*parts):
    out = b""
    for headers, data in parts:
        out += f"--{BOUNDARY}\r\n{headers}\r\n\r\n".encode() + data + b"\r\n"
    return out + f"--{BOUNDARY}--\r\n".encode()


FILE_PART = ('Content-Disposition: form-data; name="file"; filename="cat.png"', b"PNGDATA")
FIELD_PART = ('Content-Disposition: form-data; name="note"', b"hello")


def read_all(reader, data, size=3):
    out = b""
    for i in range(0, len(data), size):
        out += b"".join(reader.feed(data[i : i + size]))
    reader.finish()
    return out


def test_reader_returns_only_the_file_part_in_small_chunks():
    reader = MultipartFileReader(f"multipart/form-data; boundary={BOUNDARY}")

    data = read_all(reader, body(FIELD_PART, FILE_PART))

    assert data == b"PNGDATA"
    assert reader.filename == "cat.png"
    assert reader.found


def test_reader_without_a_file_part_complains_at_the_end():
    reader = MultipartFileReader(f"multipart/form-data; boundary={BOUNDARY}")

    with pytest.raises(MissingFilePartHttpError) as info:
        read_all(reader, body(FIELD_PART))

    assert info.value.status_code == 400
    assert not reader.found


@pytest.mark.parametrize("content_type", ["application/json", "multipart/form-data", ""])
def test_reader_needs_a_multipart_content_type(content_type):
    with pytest.raises(MalformedBodyHttpError) as info:
        MultipartFileReader(content_type)
    assert info.value.status_code == 400
