"""Signed values: ``<payload>.<base64url(HMAC-SHA256)>``, one key per purpose.

Every key is ``HMAC-SHA256(SESSION_SECRET, purpose)``, never the secret itself, so a value signed
for one purpose (a session credential) never passes as another (a share token). The payload must
not contain a dot; it is the caller's to encode (`b64encode` makes any bytes safe).
"""

import base64
import hashlib
import hmac

from convertly_core.settings import settings


def b64encode(data: bytes) -> str:
    """`data` as URL-safe base64 without padding."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64decode(text: str) -> bytes:
    """`text` decoded; `ValueError` when it is not unpadded base64url."""
    if text.endswith("="):
        raise ValueError(text)
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _key(purpose: bytes) -> bytes:
    secret = settings.session_secret.get_secret_value().encode()
    return hmac.new(secret, purpose, hashlib.sha256).digest()


def _signature(payload: str, purpose: bytes) -> str:
    return b64encode(hmac.new(_key(purpose), payload.encode(), hashlib.sha256).digest())


def sign(payload: str, *, purpose: bytes) -> str:
    """`payload` and its signature for `purpose`."""
    return f"{payload}.{_signature(payload, purpose)}"


def verify(value: str, *, purpose: bytes) -> str | None:
    """The payload of `value`; None when it is malformed or not signed for `purpose`."""
    payload, dot, signature = value.partition(".")
    if not dot or not payload or not signature or "." in signature:
        return None
    # Bytes: compare_digest raises TypeError on non-ASCII str, which a forged value can hold.
    if not hmac.compare_digest(signature.encode(), _signature(payload, purpose).encode()):
        return None
    return payload
