import hashlib
import hmac

import pytest

from convertly_api.common import signing
from convertly_core.settings import Settings

PURPOSE = b"test"


@pytest.fixture(autouse=True)
def _settings(settings, use_settings):
    use_settings(settings)


def test_sign_then_verify_round_trips():
    assert signing.verify(signing.sign("payload", purpose=PURPOSE), purpose=PURPOSE) == "payload"


def test_a_value_signed_for_another_purpose_is_rejected():
    value = signing.sign("payload", purpose=b"other")

    assert signing.verify(value, purpose=PURPOSE) is None


def test_a_value_signed_with_another_secret_is_rejected(use_settings):
    value = signing.sign("payload", purpose=PURPOSE)
    use_settings(Settings(_env_file=None, session_secret="another-secret-of-at-least-32-chars!"))

    assert signing.verify(value, purpose=PURPOSE) is None


def test_a_tampered_value_is_rejected():
    payload, _, signature = signing.sign("payload", purpose=PURPOSE).partition(".")

    assert signing.verify(f"other.{signature}", purpose=PURPOSE) is None
    assert signing.verify(f"{payload}.{signature[:-2]}AA", purpose=PURPOSE) is None


@pytest.mark.parametrize(
    "value", ["", ".", "no-dot", "abc.", ".abc", "a.b.c", "x.", "token.é", "é.é", "!!!.???"]
)
def test_malformed_values_are_rejected(value):
    assert signing.verify(value, purpose=PURPOSE) is None


def test_the_key_is_not_the_secret_itself(settings):
    """A value signed with the raw secret (the old session scheme) is rejected."""
    secret = settings.session_secret.get_secret_value().encode()
    raw = signing.b64encode(hmac.new(secret, b"payload", hashlib.sha256).digest())

    assert signing.verify(f"payload.{raw}", purpose=PURPOSE) is None


@pytest.mark.parametrize("data", [b"", b"a", b"ab", b"abc", bytes(range(256))])
def test_b64_round_trips_without_padding(data):
    text = signing.b64encode(data)

    assert "=" not in text
    assert signing.b64decode(text) == data


@pytest.mark.parametrize("text", ["YQ==", "a", "abcde"])
def test_b64decode_rejects_padded_or_invalid_text(text):
    with pytest.raises(ValueError):  # noqa: PT011 (binascii.Error is a ValueError)
        signing.b64decode(text)
