"""Sessions: the browser's cookie session and bearer tokens for scripts."""

from http import HTTPStatus

from fastapi import APIRouter

from convertly_api.common.dependencies import RedisDep
from convertly_api.common.errors import SessionExpiredHttpError, error_responses
from convertly_api.sessions.dependencies import SessionDep
from convertly_api.sessions.schemas import SessionOut, SessionTokenOut
from convertly_api.sessions.service import create_session, usage

router = APIRouter(tags=["sessions"], responses=error_responses(SessionExpiredHttpError))


@router.get("/session")
async def get_session(session: SessionDep, redis: RedisDep) -> SessionOut:
    """The current session, renewed; creates one (and its cookie) when there is none.

    Call it once at start, before other requests, so parallel first requests never create
    several sessions. Also reports what the session uses of its quotas.
    """
    found = await usage(redis, session)
    return SessionOut(
        expires_at=session.expires_at,
        storage_used=found.storage_used,
        active_conversions=found.active_conversions,
    )


@router.post("/sessions", status_code=HTTPStatus.CREATED)
async def create_token_session(redis: RedisDep) -> SessionTokenOut:
    """A new session for the CLI and scripts: send the token as ``Authorization: Bearer <token>``.

    Only for the CLI and scripts. The browser frontend must not call this endpoint or handle
    tokens: its session is the cookie, set automatically by ``GET /session``.
    """
    session = await create_session(redis)
    assert session.token is not None  # noqa: S101 - create_session always signs a token
    return SessionTokenOut(token=session.token, expires_at=session.expires_at)
