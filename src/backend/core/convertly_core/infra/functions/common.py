"""What the argument builders of every group share (``lua/common/``)."""

import json

from convertly_core.settings import settings


def key_map(keys: dict[str, int]) -> str:
    """A name -> 1-based KEYS index map for Lua functions."""
    return json.dumps(keys)


def flatten(fields: dict[str, str]) -> list[str]:
    """A hash as the flat field/value list ``HSET`` takes."""
    return [item for pair in fields.items() for item in pair]


def session_ttl_ms() -> str:
    """The lifetime of a session's event stream (the session TTL), as a function's ARGV."""
    return str(settings.session_ttl_seconds * 1000)


def finished_expiry(now: int) -> int:
    """When a conversion finished at `now` (epoch ms) expires, with its result: FILE_TTL later."""
    return now + settings.file_ttl_seconds * 1000
