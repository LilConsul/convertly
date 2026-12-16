"""Protect conversion secrets kept temporarily in Redis."""

import hmac
from typing import Final

from pydantic import TypeAdapter

from convertly_core.errors import PasswordRequired
from convertly_core.framework.options import Password
from convertly_core.settings import settings

JOB_SECRET_TTL_SECONDS: Final = 900
_OPTIONS = TypeAdapter(dict[str, Password])


def _key(purpose: bytes) -> bytes:
    return hmac.digest(settings.session_secret.get_secret_value().encode(), purpose, "sha256")


def secret_request_hash(body: bytes) -> str:
    """Keep idempotency comparisons without storing an unkeyed hash of a password."""
    return hmac.digest(_key(b"conversion-idempotency"), body, "sha256").hex()


def seal_options(conversion_id: str, secrets: dict[str, Password]) -> str:
    from nacl.encoding import Base64Encoder
    from nacl.secret import SecretBox

    box = SecretBox(_key(b"job-secrets:" + conversion_id.encode()))
    plaintext = _OPTIONS.dump_json(secrets, context={"reveal_secrets": True})
    return box.encrypt(plaintext, encoder=Base64Encoder).decode("ascii")


def open_options(conversion_id: str, sealed: str | None) -> dict[str, str]:
    from nacl.encoding import Base64Encoder
    from nacl.exceptions import CryptoError
    from nacl.secret import SecretBox

    if sealed is not None:
        box = SecretBox(_key(b"job-secrets:" + conversion_id.encode()))
        try:
            plaintext = box.decrypt(sealed.encode("ascii"), encoder=Base64Encoder)
            secrets = _OPTIONS.validate_json(plaintext)
            return {name: secret.get_secret_value() for name, secret in secrets.items()}
        except CryptoError, ValueError:
            pass
    raise PasswordRequired("The queued password is unavailable. Submit the conversion again.")
