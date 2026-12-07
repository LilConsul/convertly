"""Response models of the session endpoints."""

from datetime import datetime

from pydantic import BaseModel, Field


class SessionOut(BaseModel):
    expires_at: datetime = Field(description="When the session expires unless used again.")


class SessionTokenOut(BaseModel):
    token: str = Field(description="Send as `Authorization: Bearer <token>`. Shown only once.")
    expires_at: datetime = Field(description="When the session expires unless used again.")
