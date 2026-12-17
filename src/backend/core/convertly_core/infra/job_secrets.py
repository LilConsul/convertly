"""Protect conversion secrets kept temporarily in Redis."""

import hmac
import json
from typing import TYPE_CHECKING

from pydantic import TypeAdapter

from convertly_core.settings import settings

if TYPE_CHECKING:
    from pydantic import SecretStr

_OPTIONS = TypeAdapter(dict[str, str])


class JobSecretsError(Exception):
    """The conversion's stored credentials are missing or unreadable."""


def _job_key(conversion_id: str) -> bytes:
    key = settings.job_secret_key.get_secret_value().encode()
    return hmac.digest(key, b"job-secrets:" + conversion_id.encode(), "sha256")


def seal_options(conversion_id: str, secrets: dict[str, SecretStr]) -> str:
    from nacl.encoding import Base64Encoder
    from nacl.secret import SecretBox

    box = SecretBox(_job_key(conversion_id))
    plaintext = json.dumps({name: secret.get_secret_value() for name, secret in secrets.items()})
    return box.encrypt(plaintext.encode(), encoder=Base64Encoder).decode("ascii")


def open_options(conversion_id: str, sealed: str | None) -> dict[str, str]:
    from nacl.encoding import Base64Encoder
    from nacl.exceptions import CryptoError
    from nacl.secret import SecretBox

    if sealed is None:
        raise JobSecretsError("Encrypted job options are missing.")
    box = SecretBox(_job_key(conversion_id))
    try:
        plaintext = box.decrypt(sealed.encode("ascii"), encoder=Base64Encoder)
        return _OPTIONS.validate_json(plaintext)
    except CryptoError, ValueError:
        raise JobSecretsError("Could not decrypt job options. Check JOB_SECRET_KEY.") from None
