"""Plain HTTP header rules that are not about any one domain."""


def etag_matches(if_none_match: str | None, etag: str) -> bool:
    """Whether an ``If-None-Match`` value names this tag (weak comparison, ``*`` matches all)."""
    if if_none_match is None:
        return False
    for raw in if_none_match.split(","):
        candidate = raw.strip()
        if candidate == "*" or candidate.removeprefix("W/") == etag:
            return True
    return False
