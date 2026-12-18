"""The API's own Redis Functions (``lua/api/`` of `convertly_core.infra.functions.LIBRARY`).

Only the API calls these, so their names and argument builders live here; their Lua is in the
one library every service loads, so the API loads nothing of its own. Each function's file
documents its ``KEYS``, ``ARGV`` and reply.
"""

from typing import TYPE_CHECKING, Any, Final, Literal, cast

from convertly_core.infra import keys
from convertly_core.infra.functions import LIBRARY

if TYPE_CHECKING:
    from collections.abc import Sequence

    from convertly_core.infra.functions.loader import Args

type IdempotencyOutcome = Literal["new", "reused", "in_progress", "done"]


def touch_args(owner: str, *, now: int, ttl_ms: int) -> Args:
    """``(KEYS, ARGV)`` for `TOUCH`: renew `owner`'s session at `now` for `ttl_ms`."""
    return [keys.session(owner)], [str(now), str(ttl_ms)]


def rate_limit_args(names: Sequence[str], *, ttl_ms: int) -> Args:
    """``(KEYS, ARGV)`` for `RATE_LIMIT`: count one request in each counter of `names`.

    A new counter lives `ttl_ms`, until its window ends.
    """
    return list(names), [str(ttl_ms)]


def _counts(reply: Any) -> list[tuple[int, int]]:
    """`RATE_LIMIT`'s flat reply as ``(count, pttl)`` per counter, in order."""
    flat = [int(value) for value in reply]
    return list(zip(flat[::2], flat[1::2], strict=True))


def idempotency_args(owner: str, key: str, value: str, *, ttl_ms: int) -> Args:
    """``(KEYS, ARGV)`` of ``idem:{owner}:{key}`` for `ttl_ms`, with `value`.

    `value` is the body hash for `CLAIM_IDEMPOTENCY`, the conversion id for
    `COMPLETE_IDEMPOTENCY`.
    """
    return [keys.idem(owner, key)], [value, str(ttl_ms)]


def _claim(reply: Any) -> tuple[IdempotencyOutcome, str | None]:
    """`CLAIM_IDEMPOTENCY`'s reply: the outcome and the conversion id ('' is None)."""
    outcome, conv_id = reply
    return cast("IdempotencyOutcome", str(outcome)), (str(conv_id) or None)


# Renew a session if it exists: True renewed, False gone.
TOUCH: Final = LIBRARY.function("touch", args=touch_args, result=bool)

# Count one request against every bucket: (count, pttl) per counter.
RATE_LIMIT: Final = LIBRARY.function("rate_limit", args=rate_limit_args, result=_counts)

# Claim an idempotency key: what the caller must do, and the conversion of a `done` key.
CLAIM_IDEMPOTENCY: Final = LIBRARY.function(
    "claim_idempotency", args=idempotency_args, result=_claim
)

# Mark a claimed idempotency key done with its conversion: False when it expired meanwhile.
COMPLETE_IDEMPOTENCY: Final = LIBRARY.function(
    "complete_idempotency", args=idempotency_args, result=bool
)
