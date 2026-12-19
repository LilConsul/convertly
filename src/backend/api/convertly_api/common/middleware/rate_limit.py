"""Rate limits: every request under `/api/` counts against its session's and its IP's bucket."""

import ipaddress
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

from redis.exceptions import RedisError
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import cookie_parser

from convertly_api.common.cookies import COOKIE_NAME, bearer_token
from convertly_api.common.errors import (
    RateLimitedHttpError,
    ServiceUnavailableHttpError,
    error_response,
)
from convertly_api.common.urls import API_ROOT, API_V1
from convertly_api.sessions.service import owner_of, verify
from convertly_core.infra import keys
from convertly_core.infra.records import now_ms
from convertly_core.settings import settings

if TYPE_CHECKING:
    from collections.abc import Sequence

    from redis.asyncio import Redis
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

type Bucket = Literal["session", "upload", "write", "read"]
type LimitScope = Literal["ip", "session"]

WINDOW_MS: Final = 60_000
_UNLIMITED_PATHS: Final = frozenset({f"{API_V1}/health", f"{API_V1}/ready"})
_READ_METHODS: Final = frozenset({"GET", "HEAD"})
# (method, path) -> bucket, before the default by method; `POST /conversions` is an upload only
# when its body is multipart (a one-shot conversion), see `bucket_of`.
_ROUTES: Final[dict[tuple[str, str], Bucket]] = {
    ("POST", f"{API_V1}/sessions"): "session",
    ("POST", f"{API_V1}/files"): "upload",
}
# A share token, not a session, is the credential there: counted by IP only.
_SHARED_PREFIX: Final = f"{API_V1}/shared/"
_MULTIPART_UPLOADS: Final = frozenset({("POST", f"{API_V1}/conversions")})


def bucket_of(method: str, path: str, content_type: str) -> Bucket | None:
    """The bucket a request counts against; None for one that is never limited.

    Decided from the method and path alone, before routing, so a new route is limited without a
    change: a path not in the table is `read` for GET and HEAD and `write` for anything else.
    """
    if method == "OPTIONS" or not path.startswith(f"{API_ROOT}/") or path in _UNLIMITED_PATHS:
        return None
    if bucket := _ROUTES.get((method, path)):
        return bucket
    if (method, path) in _MULTIPART_UPLOADS and content_type.lower().startswith(
        "multipart/form-data"
    ):
        return "upload"
    return "read" if method in _READ_METHODS else "write"


def client_key(host: str | None) -> str:
    """The IP a request is counted by: an IPv6 address as its /64, an IPv4-mapped one as IPv4."""
    if host is None:
        return "unknown"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host  # not an IP (a test client, a Unix socket): counted by its name
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.IPv6Network((address, 64), strict=False))
    return str(address)


def limit_for(bucket: Bucket, scope: LimitScope) -> int:
    """Requests per minute: a session gets the setting, an IP twice it (but `session` once)."""
    match bucket:
        case "session":
            return settings.rate_limit_session_per_minute
        case "upload":
            per_session = settings.rate_limit_upload_per_minute
        case "write":
            per_session = settings.rate_limit_write_per_minute
        case "read":
            per_session = settings.rate_limit_read_per_minute
    return per_session * 2 if scope == "ip" else per_session


@dataclass(frozen=True, slots=True)
class Verdict:
    """Whether a request may pass, and the bucket with the fewest requests left."""

    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int

    def headers(self) -> dict[str, str]:
        return {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(self.remaining),
            "X-RateLimit-Reset": str(self.reset_seconds),
        }


async def hit(redis: Redis, buckets: Sequence[tuple[str, int]], *, now_ms: int) -> Verdict:
    """Count one request against each `(key, limit)` of the window that holds `now_ms`."""
    ttl_ms = (now_ms // WINDOW_MS + 1) * WINDOW_MS - now_ms
    async with redis.pipeline(transaction=True) as pipe:
        for key, _ in buckets:
            pipe.incr(key)
            pipe.pexpire(key, ttl_ms, nx=True)
            pipe.pttl(key)
        replies = await pipe.execute()
    counts = list(zip(replies[::3], replies[2::3], strict=True))
    counted = [
        (limit, count, pttl) for (_, limit), (count, pttl) in zip(buckets, counts, strict=True)
    ]
    limit, count, pttl = min(counted, key=lambda c: (c[0] - c[1], c[0]))
    return Verdict(
        allowed=all(count <= limit for limit, count, _ in counted),
        limit=limit,
        remaining=max(limit - count, 0),
        reset_seconds=max(math.ceil(pttl / 1000), 1),
    )


async def count_new_session(redis: Redis, host: str | None) -> None:
    """Count a session created by a request against its IP's `session` bucket.

    `POST /sessions` is counted by the middleware instead. Raises `429` when over the limit
    (before the session exists, so no cookie is sent); a no-op when limits are off.
    """
    if not settings.rate_limits_enabled:
        return
    now = now_ms()
    key = keys.ratelimit("ip", client_key(host), "session", now // WINDOW_MS)
    try:
        verdict = await hit(redis, [(key, limit_for("session", "ip"))], now_ms=now)
    except RedisError, OSError:
        raise ServiceUnavailableHttpError from None
    if not verdict.allowed:
        raise RateLimitedHttpError(verdict.reset_seconds, verdict.headers())


def _owner(headers: Headers) -> str | None:
    """The owner of a well-signed credential (bearer wins over the cookie), else None.

    Only the signature is checked, not whether the session still exists in Redis.
    """
    credential = bearer_token(headers.get("authorization", "")) or cookie_parser(
        headers.get("cookie", "")
    ).get(COOKIE_NAME)
    if credential is None:
        return None
    token = verify(credential)
    return owner_of(token) if token is not None else None


class RateLimitMiddleware:
    """Pure ASGI middleware: counts a request and answers `429` without reading the body.

    Installed inside the CSRF guard, so a CSRF refusal is not counted. Redis down is a `503`
    (fail closed), answered here because the exception handlers do not run outside the app.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not settings.rate_limits_enabled:
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        bucket = bucket_of(scope["method"], scope["path"], headers.get("content-type", ""))
        if bucket is None:
            await self.app(scope, receive, send)
            return
        now = now_ms()
        window = now // WINDOW_MS
        client = scope.get("client")
        ip = client_key(client[0] if client else None)
        buckets = [(keys.ratelimit("ip", ip, bucket, window), limit_for(bucket, "ip"))]
        if (
            bucket != "session"
            and not scope["path"].startswith(_SHARED_PREFIX)
            and (owner := _owner(headers)) is not None
        ):
            buckets.append(
                (keys.ratelimit("session", owner, bucket, window), limit_for(bucket, "session"))
            )
        try:
            verdict = await hit(scope["app"].state.redis, buckets, now_ms=now)
        except RedisError, OSError:
            unavailable = ServiceUnavailableHttpError()
            response = error_response(
                unavailable.status_code, unavailable.errors, unavailable.headers
            )
            await response(scope, receive, send)
            return
        if not verdict.allowed:
            error = RateLimitedHttpError(verdict.reset_seconds, verdict.headers())
            await error_response(error.status_code, error.errors, error.headers)(
                scope, receive, send
            )
            return
        await self.app(scope, receive, _with_headers(send, verdict.headers()))


def _with_headers(send: Send, extra: dict[str, str]) -> Send:
    """`send` that adds `extra` to the response's headers, keeping any the app already set."""

    async def sending(message: Message) -> None:
        if message["type"] == "http.response.start":
            response_headers = MutableHeaders(scope=message)
            for name, value in extra.items():
                response_headers.setdefault(name, value)
        await send(message)

    return sending
