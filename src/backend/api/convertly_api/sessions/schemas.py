"""Response models of the session endpoints."""

from datetime import datetime

from pydantic import BaseModel, Field


class SessionOut(BaseModel):
    expires_at: datetime = Field(
        description="When the session expires unless used again.", examples=["2026-12-11T10:00:00Z"]
    )


class SessionTokenOut(BaseModel):
    token: str = Field(
        description="Send as `Authorization: Bearer <token>`. Shown only once.",
        examples=["q3Zk1v0m7s2Yw9d4Rj8LxE5uTn6bHcAfPoGiVyKeMlI"],
    )
    expires_at: datetime = Field(
        description="When the session expires unless used again.", examples=["2026-12-11T10:00:00Z"]
    )
