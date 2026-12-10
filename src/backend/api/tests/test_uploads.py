import pytest

from convertly_api.common.errors import (
    BatchNotSupportedHttpError,
    MalformedBodyHttpError,
    MissingFilePartHttpError,
)
from convertly_api.files.uploads import TEXT_PART_LIMIT, MultipartFileReader, sanitize_filename


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("cat.png", "cat.png"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\photo.jpg", "photo.jpg"),
        ("bad\x00na\x1fme.png", "badname.png"),
        ('a<b>c:d"e|f?g*.png', "a_b_c_d_e_f_g_.png"),
        ("CON.txt", "_CON.txt"),
        ("lpt1", "_lpt1"),
        ("...hidden", "hidden"),
        ("  spaced  ", "spaced"),
        ("", "file"),
        ("../", "file"),
        ("x" * 300 + ".png", "x" * 251 + ".png"),
    ],
)
def test_sanitize_filename(raw, clean):
    assert sanitize_filename(raw) == clean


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


def text_part(name, value):
    return (f'Content-Disposition: form-data; name="{name}"', value.encode())


FIELDS = frozenset({"targets", "options"})


def test_reader_collects_named_text_parts_in_any_order():
    reader = MultipartFileReader(f"multipart/form-data; boundary={BOUNDARY}", fields=FIELDS)

    data = read_all(
        reader,
        body(
            text_part("targets", "jpg"),
            FILE_PART,
            text_part("options", '{"quality": 80}'),
            text_part("targets", "webp"),
        ),
    )

    assert data == b"PNGDATA"
    assert reader.fields == {"targets": ["jpg", "webp"], "options": ['{"quality": 80}']}


def test_reader_ignores_unnamed_text_parts():
    reader = MultipartFileReader(f"multipart/form-data; boundary={BOUNDARY}", fields=FIELDS)

    read_all(reader, body(FIELD_PART, FILE_PART, text_part("targets", "jpg")))

    assert reader.fields == {"targets": ["jpg"]}


def test_reader_without_fields_collects_nothing():
    reader = MultipartFileReader(f"multipart/form-data; boundary={BOUNDARY}")

    read_all(reader, body(text_part("targets", "jpg"), FILE_PART))

    assert reader.fields == {}


def test_text_part_over_64_kib_is_malformed():
    reader = MultipartFileReader(f"multipart/form-data; boundary={BOUNDARY}", fields=FIELDS)
    big = "x" * (TEXT_PART_LIMIT + 1)

    with pytest.raises(MalformedBodyHttpError) as info:
        read_all(reader, body(text_part("options", big), FILE_PART), size=4096)

    assert info.value.status_code == 400


def test_text_part_of_exactly_64_kib_is_accepted():
    reader = MultipartFileReader(f"multipart/form-data; boundary={BOUNDARY}", fields=FIELDS)
    value = "x" * TEXT_PART_LIMIT

    read_all(reader, body(text_part("options", value), FILE_PART), size=4096)

    assert reader.fields == {"options": [value]}


def test_before_file_sees_the_fields_sent_before_the_file():
    seen = []
    reader = MultipartFileReader(
        f"multipart/form-data; boundary={BOUNDARY}",
        fields=FIELDS,
        before_file=lambda fields: seen.append({k: list(v) for k, v in fields.items()}),
    )

    read_all(reader, body(text_part("targets", "jpg"), FILE_PART, text_part("options", "{}")))

    assert seen == [{"targets": ["jpg"]}]


def test_before_file_can_refuse_the_body():
    def refuse(_fields):
        raise BatchNotSupportedHttpError

    reader = MultipartFileReader(
        f"multipart/form-data; boundary={BOUNDARY}", fields=FIELDS, before_file=refuse
    )

    with pytest.raises(BatchNotSupportedHttpError):
        read_all(reader, body(text_part("targets", "jpg"), FILE_PART))


def test_text_part_that_is_not_utf8_is_malformed():
    reader = MultipartFileReader(f"multipart/form-data; boundary={BOUNDARY}", fields=FIELDS)
    bad = ('Content-Disposition: form-data; name="targets"', b"\xff\xfe")

    with pytest.raises(MalformedBodyHttpError):
        read_all(reader, body(bad, FILE_PART))


def test_text_parts_are_capped_in_total():
    reader = MultipartFileReader(f"multipart/form-data; boundary={BOUNDARY}", fields=FIELDS)
    half = "x" * (TEXT_PART_LIMIT // 2)
    parts = [text_part("options", half), text_part("targets", half), text_part("targets", "y")]

    with pytest.raises(MalformedBodyHttpError):
        read_all(reader, body(*parts, FILE_PART), size=4096)
