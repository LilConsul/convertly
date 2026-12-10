import base64

import pytest

from convertly_api.sessions import service as sessions
from convertly_api.shares import tokens
from convertly_core.settings import Settings

NOW = 1_800_000_000_000


@pytest.fixture(autouse=True)
def _settings(settings, use_settings):
    use_settings(settings)


def test_a_token_reads_back_its_conversion():
    token = tokens.make("c0ffee", NOW + 60_000)

    assert tokens.read(token, now_ms=NOW) == "c0ffee"


def test_an_expired_token_reads_as_none():
    token = tokens.make("c0ffee", NOW + 60_000)

    assert tokens.read(token, now_ms=NOW + 60_000) is None


def test_a_tampered_payload_reads_as_none():
    payload, _, signature = tokens.make("c0ffee", NOW + 60_000).partition(".")
    forged = base64.urlsafe_b64encode(f"other.{NOW + 60_000}".encode()).rstrip(b"=").decode()

    assert tokens.read(f"{forged}.{signature}", now_ms=NOW) is None
    assert tokens.read(f"{payload}.{signature[:-2]}AA", now_ms=NOW) is None


def test_a_token_signed_with_another_secret_reads_as_none(use_settings):
    token = tokens.make("c0ffee", NOW + 60_000)
    use_settings(Settings(_env_file=None, session_secret="another-secret-of-at-least-32-chars!"))

    assert tokens.read(token, now_ms=NOW) is None


@pytest.mark.parametrize(
    "value",
    ["", ".", "abc", "abc.", ".abc", "a.b.c", "é.é", "!!!.???", "YWJj.c2ln"],
)
def test_malformed_tokens_read_as_none(value):
    assert tokens.read(value, now_ms=NOW) is None


def test_a_payload_without_an_expiry_reads_as_none():
    assert tokens.read(_signed("c0ffee"), now_ms=NOW) is None
    assert tokens.read(_signed("c0ffee.soon"), now_ms=NOW) is None
    assert tokens.read(_signed(f".{NOW + 60_000}"), now_ms=NOW) is None


def _signed(payload: str) -> str:
    """A token over any payload, signed the way `tokens.make` signs."""
    encoded = base64.urlsafe_b64encode(payload.encode()).rstrip(b"=").decode()
    return f"{encoded}.{tokens._signature(encoded)}"


def test_a_session_credential_is_not_a_share_token(settings):
    secret = settings.session_secret.get_secret_value()
    # A session token that happens to decode to a well-formed share payload.
    payload = base64.urlsafe_b64encode(f"c0ffee.{NOW + 60_000}".encode()).rstrip(b"=").decode()
    credential = sessions.sign(payload, secret)

    assert sessions.verify(credential, secret) == payload
    assert tokens.read(credential, now_ms=NOW) is None


def test_a_share_token_is_not_a_session_credential(settings):
    token = tokens.make("c0ffee", NOW + 60_000)

    assert sessions.verify(token, settings.session_secret.get_secret_value()) is None
