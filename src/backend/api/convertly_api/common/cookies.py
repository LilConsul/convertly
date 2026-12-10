"""The session cookie's name and path, and the header that clears it."""

from typing import Final

from convertly_core.settings import settings

COOKIE_NAME: Final = "convertly_session"
COOKIE_PATH: Final = "/api"


def clear_cookie_header() -> str:
    """A ``Set-Cookie`` value that removes the session cookie."""
    secure = "; Secure" if settings.cookie_secure else ""
    return f'{COOKIE_NAME}=""; Max-Age=0; Path={COOKIE_PATH}; HttpOnly; SameSite=Strict{secure}'
