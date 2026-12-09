"""OpenAPI tweaks: the error body instead of FastAPI's 422 validation schema."""

from typing import TYPE_CHECKING, Any, Final

from fastapi.openapi.utils import get_openapi

if TYPE_CHECKING:
    from fastapi import FastAPI

_ERROR_REF: Final = {"$ref": "#/components/schemas/ErrorResponseOut"}
_UNUSED_SCHEMAS: Final = ("HTTPValidationError", "ValidationError")


def _replace_422(schema: dict[str, object]) -> None:
    paths = schema.get("paths")
    if not isinstance(paths, dict):
        return
    for operations in paths.values():
        for operation in operations.values():
            responses = operation.get("responses", {})
            if responses.pop("422", None) is not None:
                responses.setdefault(
                    "400",
                    {
                        "description": "Invalid request",
                        "content": {"application/json": {"schema": _ERROR_REF}},
                    },
                )
    components = schema.get("components")
    if isinstance(components, dict) and isinstance(components.get("schemas"), dict):
        for name in _UNUSED_SCHEMAS:
            components["schemas"].pop(name, None)


def install(app: FastAPI) -> None:
    """Build the schema once, with every ``422`` replaced by a ``400`` error body."""

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            schema = get_openapi(
                title=app.title,
                version=app.version,
                openapi_version=app.openapi_version,
                description=app.description,
                routes=app.routes,
            )
            _replace_422(schema)
            app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = openapi
