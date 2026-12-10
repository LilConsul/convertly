"""The session cookie's name and path, and the header that clears it."""

from typing import Final

from convertly_api.common.urls import API_ROOT
from convertly_core.settings import settings

COOKIE_NAME: Final = "convertly_session"
COOKIE_PATH: Final = API_ROOT
# The `request.state` attribute holding the session cookie a request sends (its Set-Cookie
# value), so an error response sends it too.
SESSION_COOKIE_STATE: Final = "session_cookie"


def bearer_token(authorization: str) -> str | None:
    """The token of an ``Authorization: Bearer <token>`` header value; None if absent or empty."""
    scheme, _, value = authorization.partition(" ")
    return value.strip() or None if scheme.lower() == "bearer" else None


def clear_cookie_header() -> str:
    """A ``Set-Cookie`` value that removes the session cookie."""
    secure = "; Secure" if settings.cookie_secure else ""
    return f'{COOKIE_NAME}=""; Max-Age=0; Path={COOKIE_PATH}; HttpOnly; SameSite=Strict{secure}'
