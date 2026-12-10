"""Response models of the public system reads."""

from pydantic import BaseModel, ConfigDict, Field

from convertly_core.framework.catalog_schemas import Catalog


class HealthOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"status": "ok"}]})

    status: str = Field(description='"ok" when the API is up.')


class FormatsOut(Catalog):
    """Every registered conversion and every converter's options.

    `available` on a target says whether a live worker can run it now.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "formats": [
                        {
                            "format": "png",
                            "category": "image",
                            "aliases": [],
                            "extensions": [".png"],
                            "mime": "image/png",
                            "targets": [
                                {
                                    "format": "webp",
                                    "converter": "image",
                                    "available": True,
                                    "reason": None,
                                }
                            ],
                        }
                    ],
                    "converters": [
                        {
                            "name": "image",
                            "categories": ["image"],
                            "options": [
                                {
                                    "name": "quality",
                                    "type": "integer",
                                    "default": 80,
                                    "has_default": True,
                                    "minimum": 1,
                                    "maximum": 100,
                                    "exclusive_minimum": False,
                                    "exclusive_maximum": False,
                                    "choices": None,
                                    "description": "Compression quality.",
                                    "targets": ["webp"],
                                }
                            ],
                        }
                    ],
                }
            ]
        }
    )


class LimitsOut(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={"examples": [{"max_upload_size": 104857600, "file_ttl_seconds": 86400}]}
    )

    max_upload_size: int = Field(description="Largest accepted upload, in bytes.")
    file_ttl_seconds: int = Field(description="How long uploads and results are kept, in seconds.")


class ReadyOut(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"status": "ready", "redis": True, "storage": True, "workers": 2}]
        }
    )

    status: str = Field(description='"ready" when the API can take work.')
    redis: bool = Field(description="Redis answers.")
    storage: bool = Field(description="Storage is writable.")
    workers: int = Field(description="Live workers in the worker registry.")
