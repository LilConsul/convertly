"""The ``Content-Digest`` request header (RFC 9530): only its ``sha-256`` member is used."""

import base64
import binascii
from typing import Final

from convertly_api.common.errors import InvalidDigestHttpError

SHA256_ALGORITHM: Final = "sha-256"
SHA256_SIZE: Final = 32


def _decode_sha256(value: str) -> bytes:
    if len(value) < 2 or not (value.startswith(":") and value.endswith(":")):  # noqa: PLR2004
        raise InvalidDigestHttpError
    try:
        raw = base64.b64decode(value[1:-1], validate=True)
    except binascii.Error:
        raise InvalidDigestHttpError from None
    if len(raw) != SHA256_SIZE:
        raise InvalidDigestHttpError
    return raw


def parse_content_digest(value: str | None) -> bytes | None:
    """The 32-byte SHA-256 in a ``Content-Digest`` value, or None without a ``sha-256`` member.

    Other algorithms and member parameters are ignored.

    Raises:
        InvalidDigestHttpError: ``400`` when the ``sha-256`` member is not a 32-byte digest.
    """
    if value is None:
        return None
    for member in value.split(","):
        key, _, item = member.split(";", 1)[0].strip().partition("=")
        if key.strip().lower() == SHA256_ALGORITHM:
            return _decode_sha256(item.strip())
    return None
