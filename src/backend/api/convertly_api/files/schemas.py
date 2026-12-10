"""Models of the file endpoints: the file, and the page and filters of the list."""

import re
from datetime import datetime
from typing import TYPE_CHECKING, Final, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator
from pydantic_core import PydanticCustomError

from convertly_api.common.filtering import FilterQuery
from convertly_api.common.ids import from_ms
from convertly_api.common.pagination import Page, PageQuery
from convertly_core.formats import FORMATS

if TYPE_CHECKING:
    from convertly_core.infra.records import FileRecord


def file_href(file_id: str) -> str:
    return f"/api/v1/files/{file_id}"


FILE_EXAMPLE: Final[dict[str, JsonValue]] = {
    "id": "3f2b8c1d9e4a4b6f8a7d5c0e1b2a3c4d",
    "name": "cat.png",
    "size": 48213,
    "format": "png",
    "category": "image",
    "sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    "created_at": "2026-12-10T10:00:00Z",
    "expires_at": "2026-12-11T10:00:00Z",
}


class FileOut(BaseModel):
    """An uploaded file or a conversion result."""

    model_config = ConfigDict(json_schema_extra={"examples": [FILE_EXAMPLE]})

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


_SHA256: Final = re.compile(r"[0-9a-f]{64}")


class FileFilters(FilterQuery):
    """Which of the session's files a list holds; only ever this session's files.

    `id` and `sha256` pick files out: a request with either that matches none of the
    session's files is ``404``, like a single resource that does not exist.
    """

    id: list[str] | None = Field(
        None, description="Only the files with these ids; may repeat. One file's metadata."
    )
    sha256: list[str] | None = Field(
        None,
        description=(
            "Only files with one of these content hashes (hex SHA-256, any case); may repeat. "
            "Lets a client skip uploading content the session already has."
        ),
    )

    @property
    def picks_files(self) -> bool:
        """Whether the query asks for particular files (by id or content) rather than a list."""
        return self.id is not None or self.sha256 is not None

    @field_validator("sha256")
    @classmethod
    def _hex_hashes(cls, hashes: list[str] | None) -> list[str] | None:
        """Lower-cased hashes; anything but 64 hex characters is refused."""
        if hashes is None:
            return None
        lowered = [value.lower() for value in hashes]
        if bad := [
            value for value, low in zip(hashes, lowered, strict=True) if not _SHA256.fullmatch(low)
        ]:
            raise PydanticCustomError(
                "invalid_sha256",
                "Not a hex SHA-256: {bad}",
                {"bad": ", ".join(sorted(set(bad)))},
            )
        return lowered


class FileListQuery(PageQuery, FileFilters):
    """The query of `GET /files`: the page and its filters."""


class FileListOut(Page[FileOut]):
    """One page of this session's files."""

    items: list[FileOut] = Field(
        description="This session's files (uploads and results) that match the filters, newest first."
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "items": [FILE_EXAMPLE],
                    "limit": 20,
                    "first": "/api/v1/files?limit=20",
                    "next": "/api/v1/files?limit=20&start=MTc5NjkwMDAwMDAwMDozZjJi",
                    "prev": None,
                }
            ]
        }
    )
