"""Response models of the public system reads."""

from pydantic import BaseModel, Field

from convertly_core.framework.catalog_schemas import Catalog


class HealthOut(BaseModel):
    status: str = Field(description='"ok" when the API is up.')


class FormatsOut(Catalog):
    """Every registered conversion and every converter's options.

    `available` on a target says whether a live worker can run it now.
    """


class LimitsOut(BaseModel):
    max_upload_size: int = Field(description="Largest accepted upload, in bytes.")
    file_ttl_seconds: int = Field(description="How long uploads and results are kept, in seconds.")


class ReadyOut(BaseModel):
    status: str = Field(description='"ready" when the API can take work.')
    redis: bool = Field(description="Redis answers.")
    storage: bool = Field(description="Storage is writable.")
    workers: int = Field(description="Live workers in the worker registry.")
