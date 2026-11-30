"""Response models. They define the OpenAPI schema the frontend types are generated from."""

from pydantic import BaseModel, Field


class HealthOut(BaseModel):
    status: str = Field(description='"ok" when the API is up.')


class FormatOut(BaseModel):
    """One supported conversion."""

    source: str = Field(description='Source format, e.g. "png".')
    target: str = Field(description='Target format, e.g. "jpg".')
    converter: str = Field(description='Name of the converter that handles it, e.g. "image".')


class LimitsOut(BaseModel):
    max_upload_size: int = Field(description="Largest accepted upload, in bytes.")
    file_ttl_seconds: int = Field(description="How long uploads and results are kept, in seconds.")
