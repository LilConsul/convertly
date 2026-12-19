"""The API's own Redis Functions (``lua/api/`` of `convertly_core.infra.functions.LIBRARY`).

Only the API calls these, so their names and argument builders live here; their Lua is in the
one library every service loads, so the API loads nothing of its own. Each function's file
documents its ``KEYS``, ``ARGV`` and reply.
"""

from typing import TYPE_CHECKING, Any, Final, Literal, cast

from convertly_core.infra import keys
from convertly_core.infra.functions import LIBRARY
from convertly_core.infra.functions.common import Key, pack

if TYPE_CHECKING:
    from convertly_core.infra.functions.loader import Args

type IdempotencyOutcome = Literal["new", "reused", "in_progress", "done"]


def touch_args(owner: str, *, now: int, ttl_ms: int) -> Args:
    """``(KEYS, ARGV)`` for `TOUCH`: renew `owner`'s session at `now` for `ttl_ms`."""
    return pack({"session": Key(keys.session(owner)), "now": str(now), "ttl": str(ttl_ms)})


def claim_idempotency_args(owner: str, key: str, body_hash: str, *, ttl_ms: int) -> Args:
    """``(KEYS, ARGV)`` for `CLAIM_IDEMPOTENCY`: claim ``idem:{owner}:{key}`` for `body_hash`."""
    return pack({"idem": Key(keys.idem(owner, key)), "body_hash": body_hash, "ttl": str(ttl_ms)})


def complete_idempotency_args(owner: str, key: str, conv_id: str, *, ttl_ms: int) -> Args:
    """``(KEYS, ARGV)`` for `COMPLETE_IDEMPOTENCY`: ``idem:{owner}:{key}`` is done as `conv_id`."""
    return pack({"idem": Key(keys.idem(owner, key)), "conv_id": conv_id, "ttl": str(ttl_ms)})


def _claim(reply: Any) -> tuple[IdempotencyOutcome, str | None]:
    """`CLAIM_IDEMPOTENCY`'s reply: the outcome and the conversion id ('' is None)."""
    outcome, conv_id = reply
    return cast("IdempotencyOutcome", str(outcome)), (str(conv_id) or None)


# Renew a session if it exists: True renewed, False gone.
TOUCH: Final = LIBRARY.function("touch", args=touch_args, result=bool)

# Claim an idempotency key: what the caller must do, and the conversion of a `done` key.
CLAIM_IDEMPOTENCY: Final = LIBRARY.function(
    "claim_idempotency", args=claim_idempotency_args, result=_claim
)

# Mark a claimed idempotency key done with its conversion: False when it expired meanwhile.
COMPLETE_IDEMPOTENCY: Final = LIBRARY.function(
    "complete_idempotency", args=complete_idempotency_args, result=bool
)
