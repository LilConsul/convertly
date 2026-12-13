"""Share tokens: a conversion id and an expiry, signed so they cannot be forged or extended.

A token is ``base64url("<conv_id>.<expires_at_ms>")``, signed by `common.signing` for the purpose
``share-link``, so a session credential never passes as a share token, nor the reverse.
"""

from typing import Final

from convertly_api.common import signing

PURPOSE: Final = b"share-link"


def make(conv_id: str, expires_at_ms: int) -> str:
    """A token for `conv_id` that is valid until `expires_at_ms` (epoch ms)."""
    return signing.sign(signing.b64encode(f"{conv_id}.{expires_at_ms}".encode()), purpose=PURPOSE)


def read(token: str, *, now_ms: int) -> str | None:
    """The conversion id in `token`; None when it is malformed, forged or expired at `now_ms`."""
    payload = signing.verify(token, purpose=PURPOSE)
    if payload is None:
        return None
    try:
        conv_id, _, expires = signing.b64decode(payload).decode("ascii").rpartition(".")
        expires_at_ms = int(expires)
    except ValueError:  # bad base64 (binascii.Error), not ASCII, no integer expiry
        return None
    if not conv_id or now_ms >= expires_at_ms:
        return None
    return conv_id
