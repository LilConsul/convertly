"""The caller's session as a FastAPI dependency, and the cookie that carries it.

A credential that is forged or whose session expired is ``401 session_expired`` (the cookie is
cleared); it never silently becomes a new, empty session.
"""

from typing import Annotated, Final

from fastapi import Depends, Request, Response

from convertly_api.common.dependencies import RedisDep
from convertly_api.common.errors import ApiError, ErrorCode
from convertly_api.sessions.service import Session, create_session, resume_session
from convertly_core.settings import settings

COOKIE_NAME: Final = "convertly_session"
COOKIE_PATH: Final = "/api"


def _credential(request: Request) -> tuple[str, bool] | None:
    """The credential and whether it came from the cookie; a bearer header wins."""
    scheme, _, value = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() == "bearer" and value:
        return value.strip(), False
    cookie = request.cookies.get(COOKIE_NAME)
    return (cookie, True) if cookie is not None else None


def _session_expired(*, clear_cookie: bool) -> ApiError:
    headers: dict[str, str] = {}
    if clear_cookie:
        secure = "; Secure" if settings.cookie_secure else ""
        headers["Set-Cookie"] = (
            f'{COOKIE_NAME}=""; Max-Age=0; Path={COOKIE_PATH}; HttpOnly; SameSite=Strict{secure}'
        )
    return ApiError(
        401,
        ErrorCode.SESSION_EXPIRED,
        "The session expired or is not valid. Get a new one from `GET /api/v1/session`.",
        headers=headers,
    )


def set_cookie(response: Response, credential: str) -> None:
    """Send the session cookie: HttpOnly, SameSite=Strict, Secure unless turned off.

    Sent again on every request that uses it, so its Max-Age slides like the session's TTL.
    """
    response.set_cookie(
        COOKIE_NAME,
        credential,
        max_age=settings.session_ttl_seconds,
        path=COOKIE_PATH,
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )


async def optional_session(request: Request, response: Response, redis: RedisDep) -> Session | None:
    """The caller's session, renewed; None without a credential; 401 for a bad or expired one."""
    found = _credential(request)
    if found is None:
        return None
    credential, from_cookie = found
    session = await resume_session(redis, credential)
    if session is None:
        raise _session_expired(clear_cookie=from_cookie)
    if from_cookie:
        set_cookie(response, credential)
    return session


type OptionalSessionDep = Annotated[Session | None, Depends(optional_session)]


async def session_or_new(
    current: OptionalSessionDep, response: Response, redis: RedisDep
) -> Session:
    """The caller's session, or a new one sent as a cookie (state-changing requests)."""
    if current is not None:
        return current
    session = await create_session(redis)
    if session.token is not None:
        set_cookie(response, session.token)
    return session


type SessionDep = Annotated[Session, Depends(session_or_new)]
