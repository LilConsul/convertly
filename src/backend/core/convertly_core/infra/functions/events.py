"""The event streams the functions append to (``lua/events/``)."""

from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys

if TYPE_CHECKING:
    from convertly_core.infra.records import ConversionRecord

# About how many entries each event stream keeps (trimmed with ``MAXLEN ~``); ``events/helpers.lua``
# declares the same number (``local EVENTS_MAXLEN``), and a test checks they agree.
EVENTS_MAXLEN: Final = 1000


def event_keys(conv: ConversionRecord) -> list[str]:
    """The two event streams a function emitting for `conv` writes: its own, then its session's."""
    return [keys.conv_events(conv.id), keys.session_events(conv.owner)]
