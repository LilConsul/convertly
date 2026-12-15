"""Human-readable byte sizes, shared by the CLI and the engine's result summary."""

_DECIMAL_STEP = 1000
_DECIMAL_UNITS = ("kB", "MB", "GB", "TB")
_ONE_DECIMAL_BELOW = 100


def _decimal_text(value: float) -> str:
    return f"{value:.1f}" if value < _ONE_DECIMAL_BELOW else f"{value:.0f}"


def human_size(n: int) -> str:
    """Decimal size: `999 B`, `1.2 kB`, `340 kB`, `1.2 MB`. One decimal below 100, none above.

    A value that rounds up to 1000 moves to the next unit (999_950 is `1.0 MB`).
    """
    if n < _DECIMAL_STEP:
        return f"{n} B"
    value = n / _DECIMAL_STEP
    index = 0
    while True:
        text = _decimal_text(value)
        if float(text) < _DECIMAL_STEP or index == len(_DECIMAL_UNITS) - 1:
            return f"{text} {_DECIMAL_UNITS[index]}"
        value /= _DECIMAL_STEP
        index += 1


def exact_size(n: int) -> str:
    """The readable size with the exact byte count: `1.2 kB (1234 bytes)`."""
    return f"{human_size(n)} ({n} bytes)"


def percent_text(percent: float) -> str:
    """A signed whole percent: `-72%`, `+12%`; `0%` when it rounds to zero (never `-0%`)."""
    whole = round(percent)
    return "0%" if whole == 0 else f"{whole:+d}%"
