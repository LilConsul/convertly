"""Plain HTTP header rules that are not about any one domain."""

import hashlib
from http import HTTPStatus
from typing import TYPE_CHECKING

from fastapi import Response

if TYPE_CHECKING:
    from fastapi import Request
    from pydantic import BaseModel


def etag_matches(if_none_match: str | None, etag: str) -> bool:
    """Whether an ``If-None-Match`` value names this tag (weak comparison, ``*`` matches all)."""
    if if_none_match is None:
        return False
    for raw in if_none_match.split(","):
        candidate = raw.strip()
        if candidate == "*" or candidate.removeprefix("W/") == etag:
            return True
    return False


def revalidated(request: Request, model: BaseModel) -> Response:
    """The JSON of `model` with an `ETag` of its content, or a bare ``304`` when the client has it.

    `Cache-Control: no-cache` lets a client keep the body but ask each time.
    """
    body = model.model_dump_json().encode()
    etag = f'"{hashlib.sha256(body).hexdigest()[:32]}"'
    headers = {"ETag": etag, "Cache-Control": "no-cache"}
    if etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=HTTPStatus.NOT_MODIFIED, headers=headers)
    return Response(body, media_type="application/json", headers=headers)
