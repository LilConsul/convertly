"""Share tokens: a conversion id and an expiry, signed so they cannot be forged or extended.

A token is ``base64url("<conv_id>.<expires_at_ms>") + "." + base64url(HMAC-SHA256)``. The key is
``HMAC-SHA256(SESSION_SECRET, "share-link")``, not the secret itself: session credentials are
signed with the secret, so a session credential never passes as a share token, nor the reverse.
"""

import base64
import hashlib
import hmac
from typing import Final

from convertly_core.settings import settings

_PURPOSE: Final = b"share-link"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    """`text` decoded; `ValueError` when it is not unpadded base64url."""
    if text.endswith("="):
        raise ValueError(text)
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _key() -> bytes:
    secret = settings.session_secret.get_secret_value().encode()
    return hmac.new(secret, _PURPOSE, hashlib.sha256).digest()


def _signature(payload: str) -> str:
    return _b64(hmac.new(_key(), payload.encode(), hashlib.sha256).digest())


def make(conv_id: str, expires_at_ms: int) -> str:
    """A token for `conv_id` that is valid until `expires_at_ms` (epoch ms)."""
    payload = _b64(f"{conv_id}.{expires_at_ms}".encode())
    return f"{payload}.{_signature(payload)}"


def read(token: str, *, now_ms: int) -> str | None:
    """The conversion id in `token`; None when it is malformed, forged or expired at `now_ms`."""
    payload, dot, signature = token.partition(".")
    if not dot or not payload or not signature or "." in signature:
        return None
    # Bytes: compare_digest raises TypeError on non-ASCII str, which a forged token can hold.
    if not hmac.compare_digest(signature.encode(), _signature(payload).encode()):
        return None
    try:
        conv_id, _, expires = _unb64(payload).decode("ascii").rpartition(".")
        expires_at_ms = int(expires)
    except ValueError:  # bad base64 (binascii.Error), not ASCII, no integer expiry
        return None
    if not conv_id or now_ms >= expires_at_ms:
        return None
    return conv_id
