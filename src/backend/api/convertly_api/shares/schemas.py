"""Request and response models of the share routes and the shared download's href."""

from datetime import datetime
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from convertly_api.common.urls import API_V1
from convertly_core.settings import Settings, settings

SHARED_HREF: Final = f"{API_V1}/shared"
MIN_TTL_SECONDS: Final = 60
MAX_TTL_SECONDS: Final = 24 * 60 * 60
# The setting's own default, shown in the schema; the live value can differ.
DEFAULT_TTL_SECONDS: Final = Settings.model_fields["share_link_ttl_seconds"].default


def shared_href(token: str) -> str:
    return f"{SHARED_HREF}/{token}"


class ShareIn(BaseModel):
    """How long a share link lives; the body is optional."""

    model_config = ConfigDict(extra="forbid")

    ttl_seconds: int = Field(
        # A factory, so the value follows the running settings; the schema still shows one.
        default_factory=lambda: settings.share_link_ttl_seconds,
        json_schema_extra={"default": DEFAULT_TTL_SECONDS},
        ge=MIN_TTL_SECONDS,
        le=MAX_TTL_SECONDS,
        description="Seconds the link lives, 60 to 86400; `SHARE_LINK_TTL_SECONDS` (600 by "
        "default) when left out. Never longer than the result itself.",
        examples=[600],
    )


class ShareOut(BaseModel):
    """A link anyone can download the result from, without a session, until it expires."""

    url: str = Field(
        description="The download path; `GET` it from any client, no session needed.",
        examples=[f"{SHARED_HREF}/YzBmZmVlLjE4MDAwMDAwMDAwMDA.q7Vd2d0m1Yx9fQ"],
    )
    expires_at: datetime = Field(
        description="When the link stops working: the requested ttl, or the result's own "
        "expiry when that comes first. Deleting the result ends it at once.",
        examples=["2026-12-10T10:10:00Z"],
    )
