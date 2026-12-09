"""Response models of the public system reads."""

from pydantic import BaseModel, Field


class HealthOut(BaseModel):
    status: str = Field(description='"ok" when the API is up.')


class FormatOut(BaseModel):
    """One supported conversion."""

    source: str = Field(description='Source format, e.g. "png".')
    target: str = Field(description='Target format, e.g. "jpg".')
    converter: str = Field(description='Name of the converter that handles it, e.g. "image".')
    available: bool = Field(
        description="Whether a live worker can run it now; false while no worker can."
    )


class LimitsOut(BaseModel):
    max_upload_size: int = Field(description="Largest accepted upload, in bytes.")
    file_ttl_seconds: int = Field(description="How long uploads and results are kept, in seconds.")


class ReadyOut(BaseModel):
    status: str = Field(description='"ready" when the API can take work.')
    redis: bool = Field(description="Redis answers.")
    storage: bool = Field(description="Storage is writable.")
    workers: int = Field(description="Live workers in the worker registry.")
