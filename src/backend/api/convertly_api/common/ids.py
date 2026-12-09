"""Ids and timestamps the domains share."""

import uuid
from datetime import UTC, datetime


def new_id() -> str:
    """A random id for a file or conversion (32 hex characters)."""
    return uuid.uuid4().hex


def from_ms(ms: int) -> datetime:
    """An epoch-milliseconds timestamp from a record, as an aware UTC datetime."""
    return datetime.fromtimestamp(ms / 1000, tz=UTC)
