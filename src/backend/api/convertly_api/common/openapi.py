"""OpenAPI tweaks: the error body instead of FastAPI's 422 validation schema.

Also the small pieces the domains' ``openapi.py`` modules build their hand-written parts from.
"""

from http import HTTPStatus
from typing import TYPE_CHECKING, Any, Final, Literal

from fastapi.openapi.utils import get_openapi

from convertly_api.common.errors import (
    ERROR_RESPONSE_REF,
    BadRequestHttpError,
    CsrfHeaderMissingHttpError,
    ErrorResponseOut,
    InvalidFieldHttpError,
    MissingFieldHttpError,
    RateLimitedHttpError,
    ServiceUnavailableHttpError,
    error_responses,
)

if TYPE_CHECKING:
    from fastapi import FastAPI
    from pydantic import BaseModel

_UNUSED_SCHEMAS: Final = ("HTTPValidationError", "ValidationError")

# The schema of a body or part that is raw bytes.
BINARY: Final = {"type": "string", "format": "binary"}


def header(description: str) -> dict[str, object]:
    """A documented string response header."""
    return {"description": description, "schema": {"type": "string"}}


_ETAG: Final = header('A hash of the body, quoted: `"<hex>"`. It changes with the content.')
_NO_CACHE: Final = header("Always `no-cache`: cache it, but revalidate each time.")

# The `200` headers of a read that revalidates; merged into a route's `responses`, FastAPI keeps
# the `$ref` of its response model.
REVALIDATED: Final[dict[int | str, dict[str, Any]]] = {
    HTTPStatus.OK: {"headers": {"ETag": _ETAG, "Cache-Control": _NO_CACHE}}
}

# The `304` of a read that revalidates with `ETag` (`common.http.revalidated`).
NOT_MODIFIED: Final[dict[int | str, dict[str, Any]]] = {
    HTTPStatus.NOT_MODIFIED: {
        "description": "`If-None-Match` matches the current `ETag`; no body",
        "headers": {
            "ETag": _ETAG,
            "Cache-Control": _NO_CACHE,
        },
    }
}

# `revalidated` reads the header itself, so it is no parameter of the route.
IF_NONE_MATCH_PARAMETER: Final = {
    "parameters": [
        {
            "name": "If-None-Match",
            "in": "header",
            "required": False,
            "description": "A cached `ETag` (or `*`); a match answers `304` with no body.",
            "schema": {"type": "string"},
        }
    ]
}

_MUTATING: Final = ("post", "put", "patch", "delete")
_UNLIMITED: Final = frozenset({"health", "ready"})
_RATE_LIMIT_HEADERS: Final = {
    "X-RateLimit-Limit": "Requests allowed per minute by the bucket with the fewest left.",
    "X-RateLimit-Remaining": "Requests left in that bucket this minute.",
    "X-RateLimit-Reset": "Seconds until the minute ends and the bucket resets.",
}


def _merge(responses: dict[str, Any], documented: dict[int | str, dict[str, Any]]) -> None:
    """Add `documented` error entries to `responses`, keeping what a status already says."""
    for status, entry in documented.items():
        current = responses.setdefault(str(status), entry)
        if current is entry:
            continue
        lines = current["description"].split("<br>")
        lines += [line for line in entry["description"].split("<br>") if line not in lines]
        current["description"] = "<br>".join(lines)
        content = current.setdefault("content", {}).setdefault("application/json", {})
        content.setdefault("schema", ERROR_RESPONSE_REF)
        for key, example in entry["content"]["application/json"]["examples"].items():
            content.setdefault("examples", {}).setdefault(key, example)


def _document_rate_limit(operation: dict[str, Any]) -> None:
    """Add the `429` (with its headers) and the `503` (Redis down) to an operation the limits apply to."""
    if operation.get("operationId") in _UNLIMITED:
        return
    responses = operation["responses"]
    _merge(responses, error_responses(RateLimitedHttpError, ServiceUnavailableHttpError))
    responses["429"]["headers"] = {
        **{name: header(text) for name, text in _RATE_LIMIT_HEADERS.items()},
        "Retry-After": header("Seconds to wait before retrying."),
    }


def _document_errors(schema: dict[str, object]) -> None:
    """Replace every ``422`` by the ``400`` error body and add the ``403`` to the writes and the ``429`` to every limited route."""
    paths = schema.get("paths")
    if not isinstance(paths, dict):
        return
    for operations in paths.values():
        for method, operation in operations.items():
            responses = operation.setdefault("responses", {})
            if responses.pop("422", None) is not None:
                _merge(responses, error_responses(MissingFieldHttpError, InvalidFieldHttpError))
            _merge(responses, error_responses(BadRequestHttpError))
            if method in _MUTATING:
                _merge(responses, error_responses(CsrfHeaderMissingHttpError))
            _document_rate_limit(operation)
    components = schema.get("components")
    if isinstance(components, dict) and isinstance(components.get("schemas"), dict):
        for name in _UNUSED_SCHEMAS:
            components["schemas"].pop(name, None)


def _add_schema(
    schema: dict[str, Any],
    model: type[BaseModel],
    mode: Literal["validation", "serialization"],
) -> None:
    """Register `model` (and the models it uses) in the schema's components."""
    model_schema = model.model_json_schema(mode=mode, ref_template="#/components/schemas/{model}")
    schemas = schema.setdefault("components", {}).setdefault("schemas", {})
    for name, definition in model_schema.pop("$defs", {}).items():
        schemas.setdefault(name, definition)
    schemas.setdefault(model.__name__, model_schema)


def install(app: FastAPI) -> None:
    """Build the schema once, with the ``400`` and ``403`` error bodies documented.

    `ErrorResponseOut`, which `error_responses` refers to by ``$ref``, is registered here.
    """

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            schema = get_openapi(
                title=app.title,
                version=app.version,
                openapi_version=app.openapi_version,
                description=app.description,
                routes=app.routes,
            )
            _add_schema(schema, ErrorResponseOut, "serialization")
            _document_errors(schema)
            app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = openapi
