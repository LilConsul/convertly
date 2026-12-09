"""Cancelling a running conversion from outside it.

The caller (the worker) enters `cancel_scope` with a check that says whether the conversion
was cancelled. `run_tool` polls it while a program runs and `Converter.report_progress` calls
`raise_if_cancelled` between steps, so a converter stops without knowing who asked. The check
is context-local: it follows the conversion into ``asyncio.to_thread`` and never leaks into
another conversion running at the same time.
"""

import contextlib
from contextvars import ContextVar
from typing import TYPE_CHECKING

from convertly_core.errors import ConversionCancelledError

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

type CancelCheck = Callable[[], bool]

_check: ContextVar[CancelCheck | None] = ContextVar("convertly_cancel_check", default=None)


@contextlib.contextmanager
def cancel_scope(check: CancelCheck | None) -> Generator[None]:
    """Use `check` as the cancel check inside the block; None never cancels."""
    token = _check.set(check)
    try:
        yield
    finally:
        _check.reset(token)


def is_cancelled() -> bool:
    """Whether the current scope's check says the conversion was cancelled."""
    check = _check.get()
    return check is not None and check()


def raise_if_cancelled() -> None:
    """Stop the conversion if it was cancelled.

    Raises:
        ConversionCancelledError: The current scope's check returned True.
    """
    if is_cancelled():
        raise ConversionCancelledError("The conversion was cancelled")
