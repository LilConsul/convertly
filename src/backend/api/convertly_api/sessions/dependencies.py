"""The caller's session as a FastAPI dependency, and the cookie that carries it.

A credential that is forged or whose session expired is ``401 session_expired`` (the cookie is
cleared); it never silently becomes a new, empty session.
"""

from typing import Annotated

from fastapi import Depends, Request, Response

from convertly_api.common.cookies import COOKIE_NAME, COOKIE_PATH, SESSION_COOKIE_STATE
from convertly_api.common.dependencies import RedisDep
from convertly_api.common.errors import SessionExpiredHttpError
from convertly_api.sessions.service import Session, create_session, resume_session
from convertly_core.settings import settings


def _credential(request: Request) -> tuple[str, bool] | None:
    """The credential and whether it came from the cookie; a bearer header wins."""
    scheme, _, value = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() == "bearer" and value:
        return value.strip(), False
    cookie = request.cookies.get(COOKIE_NAME)
    return (cookie, True) if cookie is not None else None


def set_cookie(request: Request, response: Response, credential: str) -> None:
    """Send the session cookie: HttpOnly, SameSite=Strict, Secure unless turned off.

    Sent again on every request that uses it, so its Max-Age slides like the session's TTL.
    The value is also kept on `request.state`: the error handlers send it on an error response,
    so a session this request created is never lost (a one-shot submit may have stored a file
    in it before failing).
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
    setattr(request.state, SESSION_COOKIE_STATE, response.headers.getlist("set-cookie")[-1])


async def optional_session(request: Request, response: Response, redis: RedisDep) -> Session | None:
    """The caller's session, renewed; None without a credential; 401 for a bad or expired one."""
    found = _credential(request)
    if found is None:
        return None
    credential, from_cookie = found
    session = await resume_session(redis, credential)
    if session is None:
        raise SessionExpiredHttpError(clear_cookie=from_cookie)
    if from_cookie:
        set_cookie(request, response, credential)
    return session


type OptionalSessionDep = Annotated[Session | None, Depends(optional_session)]


async def session_or_new(
    current: OptionalSessionDep, request: Request, response: Response, redis: RedisDep
) -> Session:
    """The caller's session, or a new one sent as a cookie (state-changing requests)."""
    if current is not None:
        return current
    session = await create_session(redis)
    if session.token is not None:
        set_cookie(request, response, session.token)
    return session


type SessionDep = Annotated[Session, Depends(session_or_new)]
