"""What the argument builders of every group share (``lua/common/``)."""

import json
from collections.abc import Mapping, Sequence

from convertly_core.settings import settings

type KeyTree = str | Mapping[str, KeyTree] | Sequence[KeyTree]


def named_keys(tree: KeyTree) -> tuple[list[str], str]:
    """Flatten a named key tree and encode its matching 1-based KEYS index tree."""
    flat: list[str] = []

    def index(node: KeyTree) -> object:
        if isinstance(node, str):
            flat.append(node)
            return len(flat)
        if isinstance(node, Mapping):
            return {name: index(child) for name, child in node.items()}
        return [index(child) for child in node]

    return flat, json.dumps(index(tree))


def flatten(fields: dict[str, str]) -> list[str]:
    """A hash as the flat field/value list ``HSET`` takes."""
    return [item for pair in fields.items() for item in pair]


def session_ttl_ms() -> str:
    """The lifetime of a session's event stream (the session TTL), as a function's ARGV."""
    return str(settings.session_ttl_seconds * 1000)


def finished_expiry(now: int) -> int:
    """When a conversion finished at `now` (epoch ms) expires, with its result: FILE_TTL later."""
    return now + settings.file_ttl_seconds * 1000
