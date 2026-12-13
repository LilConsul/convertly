import pytest

from convertly_api.common import signing
from convertly_api.sessions import service as sessions
from convertly_api.shares import tokens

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
    _, _, signature = tokens.make("c0ffee", NOW + 60_000).partition(".")
    forged = signing.b64encode(f"other.{NOW + 60_000}".encode())

    assert tokens.read(f"{forged}.{signature}", now_ms=NOW) is None


@pytest.mark.parametrize("value", ["", "abc", "a.b.c", "YWJj.c2ln"])
def test_malformed_tokens_read_as_none(value):
    assert tokens.read(value, now_ms=NOW) is None


def test_a_payload_without_an_expiry_reads_as_none():
    assert tokens.read(_signed("c0ffee"), now_ms=NOW) is None
    assert tokens.read(_signed("c0ffee.soon"), now_ms=NOW) is None
    assert tokens.read(_signed(f".{NOW + 60_000}"), now_ms=NOW) is None


def test_a_payload_that_is_not_base64_reads_as_none():
    assert tokens.read(signing.sign("!!!", purpose=tokens.PURPOSE), now_ms=NOW) is None
    assert tokens.read(signing.sign("YQ==", purpose=tokens.PURPOSE), now_ms=NOW) is None


def _signed(payload: str) -> str:
    """A token over any payload, signed the way `tokens.make` signs."""
    return signing.sign(signing.b64encode(payload.encode()), purpose=tokens.PURPOSE)


def test_a_session_credential_is_not_a_share_token():
    # A session token that happens to decode to a well-formed share payload.
    payload = signing.b64encode(f"c0ffee.{NOW + 60_000}".encode())
    credential = sessions.sign(payload)

    assert sessions.verify(credential) == payload
    assert tokens.read(credential, now_ms=NOW) is None


def test_a_share_token_is_not_a_session_credential():
    token = tokens.make("c0ffee", NOW + 60_000)

    assert sessions.verify(token) is None
