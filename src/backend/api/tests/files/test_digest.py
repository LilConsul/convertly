import base64

import pytest

from convertly_api.common.errors import InvalidDigestHttpError
from convertly_api.files.digest import parse_content_digest

RAW = bytes(range(32))


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def test_absent_header_is_none():
    assert parse_content_digest(None) is None


def test_sha256_member_returns_its_bytes():
    assert parse_content_digest(f"sha-256=:{b64(RAW)}:") == RAW


def test_sha256_is_picked_among_other_members():
    value = f"sha-512=:{b64(bytes(64))}:, sha-256=:{b64(RAW)}:"

    assert parse_content_digest(value) == RAW


def test_only_other_algorithms_is_none():
    assert parse_content_digest(f"sha-512=:{b64(bytes(64))}:") is None


def test_parameters_are_ignored():
    assert parse_content_digest(f"sha-256=:{b64(RAW)}:;foo=1") == RAW


@pytest.mark.parametrize("value", ["sha-256=abc", "sha-256=:!!!:", f"sha-256=:{b64(RAW[:31])}:"])
def test_malformed_sha256_is_invalid_field(value):
    with pytest.raises(InvalidDigestHttpError) as caught:
        parse_content_digest(value)

    assert caught.value.target is not None
    assert caught.value.target.name == "Content-Digest"
