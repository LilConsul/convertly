"""What the argument builders of every group share (``lua/common/``)."""

import json
from collections.abc import Mapping, Sequence

from convertly_core.settings import settings

type ArgumentTree = object


class Key(str):
    """A Redis key in a named argument tree."""

    __slots__ = ()


def pack(tree: ArgumentTree) -> tuple[list[str], list[str]]:
    """Build ``(KEYS, ARGV)`` from one named argument tree."""
    flat: list[str] = []

    def encode(node: ArgumentTree) -> object:
        if isinstance(node, Key):
            flat.append(node)
            return {"$key": len(flat)}
        if isinstance(node, Mapping):
            return {name: encode(child) for name, child in node.items()}
        if isinstance(node, Sequence) and not isinstance(node, (str, bytes, bytearray)):
            return [encode(child) for child in node]
        return node

    return flat, [json.dumps(encode(tree))]


def flatten(fields: dict[str, str]) -> list[str]:
    """A hash as the flat field/value list ``HSET`` takes."""
    return [item for pair in fields.items() for item in pair]


def session_ttl_ms() -> str:
    """The lifetime of a session's event stream (the session TTL), as a function's ARGV."""
    return str(settings.session_ttl_seconds * 1000)


def finished_expiry(now: int) -> int:
    """When a conversion finished at `now` (epoch ms) expires, with its result: FILE_TTL later."""
    return now + settings.file_ttl_seconds * 1000
