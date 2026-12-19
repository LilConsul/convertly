"""The caller's session as a FastAPI dependency, and the cookie that carries it.

A credential that is forged or whose session expired is ``401 session_expired`` (the cookie is
cleared); it never silently becomes a new, empty session.

The two ways to send it are FastAPI security schemes, so the OpenAPI schema lists them on every
route that reads a session and ``/api/docs`` offers *Authorize*: a bearer token (from
``POST /sessions``, for the CLI and scripts) and the session cookie (the browser's). Neither
refuses a request by itself (``auto_error=False``); `optional_session` decides.
"""

from typing import Annotated

from fastapi import Depends, Request, Response
from fastapi.security import APIKeyCookie, HTTPAuthorizationCredentials, HTTPBearer

from convertly_api.common.cookies import (
    COOKIE_NAME,
    COOKIE_PATH,
    SESSION_COOKIE_STATE,
)
from convertly_api.common.dependencies import RedisDep
from convertly_api.common.errors import SessionExpiredHttpError
from convertly_api.common.middleware.rate_limit import count_new_session
from convertly_api.sessions.service import Session, create_session, resume_session
from convertly_core.settings import settings

_bearer = HTTPBearer(
    scheme_name="SessionToken",
    description="The token from `POST /sessions` (CLI and scripts). Exempt from the CSRF header.",
    auto_error=False,
)
_cookie = APIKeyCookie(
    name=COOKIE_NAME,
    scheme_name="SessionCookie",
    description=(
        "The browser's session cookie, set by `GET /session` or the first write. Writes that use "
        "it need an `X-Requested-With` header; `/api/docs` adds one itself."
    ),
    auto_error=False,
)

type BearerCredentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
type CookieCredential = Annotated[str | None, Depends(_cookie)]


def _credential(bearer: BearerCredentials, cookie: CookieCredential) -> tuple[str, bool] | None:
    """The credential and whether it came from the cookie; a non-empty bearer token wins."""
    if bearer is not None and (token := bearer.credentials.strip()):
        return token, False
    return (cookie, True) if cookie is not None else None


def set_cookie(request: Request, response: Response, credential: str) -> None:
    """Send the session cookie: HttpOnly, SameSite=Strict, Secure unless turned off.

    Sent again on every request that uses it, so its Max-Age slides like the session's TTL.
    The value is also kept on `request.state`: the error handlers send it on an error response,
    so a session this request created is never lost.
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


async def optional_session(
    request: Request,
    response: Response,
    redis: RedisDep,
    found: Annotated[tuple[str, bool] | None, Depends(_credential)],
) -> Session | None:
    """The caller's session, renewed; None without a credential; 401 for a bad or expired one."""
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
    await count_new_session(redis, request.client.host if request.client else None)
    session = await create_session(redis)
    if session.token is not None:
        set_cookie(request, response, session.token)
    return session


type SessionDep = Annotated[Session, Depends(session_or_new)]
