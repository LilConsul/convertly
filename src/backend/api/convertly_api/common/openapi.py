"""OpenAPI tweaks: the error body instead of FastAPI's 422 validation schema."""

from typing import TYPE_CHECKING, Any, Final

from fastapi.openapi.utils import get_openapi

from convertly_api.common.errors import (
    ERROR_RESPONSE_REF,
    BadRequestHttpError,
    CsrfHeaderMissingHttpError,
    ErrorResponseOut,
    InvalidFieldHttpError,
    MissingFieldHttpError,
    error_responses,
)

if TYPE_CHECKING:
    from fastapi import FastAPI

_UNUSED_SCHEMAS: Final = ("HTTPValidationError", "ValidationError")


_MUTATING: Final = ("post", "put", "patch", "delete")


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


def _document_errors(schema: dict[str, object]) -> None:
    """Replace every ``422`` by the ``400`` error body and add the ``403`` to the writes."""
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
    components = schema.get("components")
    if isinstance(components, dict) and isinstance(components.get("schemas"), dict):
        for name in _UNUSED_SCHEMAS:
            components["schemas"].pop(name, None)


def _add_error_schemas(schema: dict[str, Any]) -> None:
    """Register `ErrorResponseOut`, which `error_responses` refers to but never puts in `model`."""
    error_schema = ErrorResponseOut.model_json_schema(
        mode="serialization", ref_template="#/components/schemas/{model}"
    )
    schemas = schema.setdefault("components", {}).setdefault("schemas", {})
    for name, definition in error_schema.pop("$defs", {}).items():
        schemas.setdefault(name, definition)
    schemas.setdefault(ErrorResponseOut.__name__, error_schema)


def install(app: FastAPI) -> None:
    """Build the schema once, with the ``400`` and ``403`` error bodies documented."""

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            schema = get_openapi(
                title=app.title,
                version=app.version,
                openapi_version=app.openapi_version,
                description=app.description,
                routes=app.routes,
            )
            _add_error_schemas(schema)
            _document_errors(schema)
            app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = openapi
