"""Response models of the session endpoints."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class SessionOut(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={"examples": [{"expires_at": "2026-12-11T10:00:00Z"}]}
    )

    expires_at: datetime = Field(description="When the session expires unless used again.")


class SessionTokenOut(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "token": "q3Zk1v0m7s2Yw9d4Rj8LxE5uTn6bHcAfPoGiVyKeMlI",
                    "expires_at": "2026-12-11T10:00:00Z",
                }
            ]
        }
    )

    token: str = Field(description="Send as `Authorization: Bearer <token>`. Shown only once.")
    expires_at: datetime = Field(description="When the session expires unless used again.")
