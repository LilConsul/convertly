"""Response models of the file endpoints."""

from datetime import datetime
from typing import TYPE_CHECKING, Self

from pydantic import BaseModel, Field

from convertly_api.common.ids import from_ms
from convertly_core.formats import FORMATS

if TYPE_CHECKING:
    from convertly_core.infra.records import FileRecord


def file_href(file_id: str) -> str:
    return f"/api/v1/files/{file_id}"


class FileOut(BaseModel):
    """An uploaded file or a conversion result."""

    id: str
    name: str = Field(description="Sanitised original file name.")
    size: int = Field(description="Size in bytes.")
    format: str = Field(description='Format detected from the content, e.g. "png".')
    category: str | None = Field(
        description='What kind of file it is, e.g. "image"; null for a format no longer known.'
    )
    sha256: str = Field(description="Hex SHA-256 of the content.")
    created_at: datetime
    expires_at: datetime

    @classmethod
    def of(cls, record: FileRecord) -> Self:
        return cls(
            id=record.id,
            name=record.name,
            size=record.size,
            format=record.format,
            category=fmt.category if (fmt := FORMATS.get(record.format)) else None,
            sha256=record.sha256,
            created_at=from_ms(record.created_at),
            expires_at=from_ms(record.expires_at),
        )


class FileListOut(BaseModel):
    """Files matching a lookup."""

    items: list[FileOut]
