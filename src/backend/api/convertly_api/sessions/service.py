"""Anonymous sessions: signed random tokens, in a cookie (browsers) or a bearer header (scripts).

A token is 256 random bits, sent as ``<token>.<HMAC-SHA256(SESSION_SECRET, token)>``. Forged
values are rejected by signature without a lookup. The server keeps only the token's SHA-256
(the "owner") in ``session:{owner}``, with a sliding TTL renewed on every use.
"""

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING

from convertly_api.common.ids import from_ms
from convertly_api.conversions import repository as conversions
from convertly_api.files import repository as files
from convertly_api.sessions import repository
from convertly_core.infra.records import now_ms
from convertly_core.settings import settings

if TYPE_CHECKING:
    from datetime import datetime

    from redis.asyncio import Redis


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _signature(token: str, secret: str) -> str:
    return _b64(hmac.new(secret.encode(), token.encode(), hashlib.sha256).digest())


def sign(token: str, secret: str) -> str:
    """The credential sent to the client: the token and its signature."""
    return f"{token}.{_signature(token, secret)}"


def verify(value: str, secret: str) -> str | None:
    """The token inside a credential, or None when it is malformed or the signature is wrong."""
    token, dot, signature = value.partition(".")
    if not dot or not token or not signature or "." in signature:
        return None
    # Bytes: compare_digest raises TypeError on non-ASCII str, which a forged cookie can hold.
    if not hmac.compare_digest(signature.encode(), _signature(token, secret).encode()):
        return None
    return token


def owner_of(token: str) -> str:
    """The id records are stored under: the token's SHA-256, never the token itself."""
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Session:
    """The caller's session. `owner` is what files and conversions record."""

    owner: str
    expires_at: datetime
    token: str | None = None  # the signed credential; only set when the session was just made


@dataclass(frozen=True, slots=True)
class Usage:
    """What a session uses of its quotas now."""

    storage_used: int
    active_conversions: int


def _ttl_ms() -> int:
    return settings.session_ttl_seconds * 1000


def _secret() -> str:
    return settings.session_secret.get_secret_value()


async def create_session(redis: Redis) -> Session:
    """Start a new session and return it with its signed credential."""
    token = secrets.token_urlsafe(32)
    owner = owner_of(token)
    now = now_ms()
    await repository.create(redis, owner, now=now, ttl_ms=_ttl_ms())
    return Session(owner=owner, expires_at=from_ms(now + _ttl_ms()), token=sign(token, _secret()))


async def resume_session(redis: Redis, credential: str) -> Session | None:
    """The session behind `credential`, renewed; None when it is forged or has expired."""
    token = verify(credential, _secret())
    if token is None:
        return None
    owner = owner_of(token)
    now = now_ms()
    if not await repository.touch(redis, owner, now=now, ttl_ms=_ttl_ms()):
        return None
    return Session(owner=owner, expires_at=from_ms(now + _ttl_ms()))


async def usage(redis: Redis, session: Session) -> Usage:
    """The bytes the session's files take and how many of its conversions are active."""
    return Usage(
        storage_used=await files.storage_used(redis, session.owner),
        active_conversions=await conversions.active_count(redis, session.owner),
    )
