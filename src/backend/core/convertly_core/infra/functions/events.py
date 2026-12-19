"""The event streams the functions append to (``lua/events/``)."""

from typing import TYPE_CHECKING, Final

from convertly_core.infra import keys
from convertly_core.infra.functions.common import Key

if TYPE_CHECKING:
    from convertly_core.infra.records import ConversionRecord

# About how many entries each event stream keeps (trimmed with ``MAXLEN ~``); ``events/helpers.lua``
# declares the same number (``local EVENTS_MAXLEN``), and a test checks they agree.
EVENTS_MAXLEN: Final = 1000


def emit_keys(conv: ConversionRecord) -> dict[str, Key]:
    """The named KEYS a function emitting for `conv` needs, in ``emit``'s field names.

    The conversion's hash (``key``) and the two event streams `emit` appends to: its own
    (``events``), then its session's (``session_events``).
    """
    return {
        "key": Key(keys.conv(conv.id)),
        "events": Key(keys.conv_events(conv.id)),
        "session_events": Key(keys.session_events(conv.owner)),
    }
