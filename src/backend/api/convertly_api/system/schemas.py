"""Response models of the public system reads."""

from pydantic import BaseModel, Field

from convertly_core.framework.catalog_schemas import Catalog


class HealthOut(BaseModel):
    status: str = Field(description='"ok" when the API is up.', examples=["ok"])


class FormatsOut(Catalog):
    """Every registered conversion and every converter's options.

    `available` on a target says whether a live worker can run it now.
    """


class RateLimitsOut(BaseModel):
    """Requests per minute, per bucket. One session gets this many; one IP gets twice that."""

    session: int = Field(
        description="Sessions one IP may create per minute (counted per IP only, no doubling).",
        examples=[10],
    )
    upload: int = Field(
        description="Upload requests per minute for one session; one IP gets twice that.",
        examples=[30],
    )
    write: int = Field(
        description="Other state-changing requests per minute for one session; "
        "one IP gets twice that.",
        examples=[60],
    )
    read: int = Field(
        description="Read requests per minute for one session; one IP gets twice that.",
        examples=[600],
    )


class LimitsOut(BaseModel):
    max_upload_size: int = Field(
        description="Largest accepted upload, in bytes.",
        examples=[100 * 1024 * 1024],  # 100 MiB
    )
    file_ttl_seconds: int = Field(
        description="How long uploads and results are kept, in seconds.", examples=[86400]
    )
    session_storage_quota: int = Field(
        description="Bytes one session's uploads and results may take together.",
        examples=[2000000000],
    )
    max_active_conversions: int = Field(
        description="Conversions one session may have queued or running at once.", examples=[10]
    )
    max_batch_items: int = Field(
        description="Items (file x target pairs) one batch may have.", examples=[500]
    )
    max_batch_bytes: int = Field(
        description="Source bytes one batch may convert, its files counted once each.",
        examples=[2000000000],
    )
    max_zip_uncompressed_size: int = Field(
        description="Bytes a zip batch archive may unpack to in total.",
        examples=[2000000000],
    )
    max_zip_ratio: int = Field(
        description="Most an entry of 1 MiB or more may expand vs its compressed size.",
        examples=[100],
    )
    max_open_batches: int = Field(
        description="Unfinished batches one session may have at once; their items beyond "
        "`max_active_conversions` wait as `held`.",
        examples=[5],
    )
    max_input_size: int = Field(
        description="Largest input a converter accepts, in bytes; also covers files "
        "unpacked from a zip.",
        examples=[200_000_000],
    )
    max_image_pixels: int = Field(
        description="Most pixels an image may have.", examples=[100_000_000]
    )
    max_media_duration: float = Field(
        description="Longest part of a video one conversion may read, in seconds; of a longer "
        "file, a part can be converted with the `start` and `duration` options.",
        examples=[3600.0],
    )
    conversion_timeout_seconds: float = Field(
        description="Longest one conversion may run, in seconds.", examples=[900.0]
    )
    queue_timeout_seconds: float = Field(
        description="Longest a conversion may wait in the queue before it fails with "
        "`timeout`, in seconds.",
        examples=[86400.0],
    )
    rate_limits: RateLimitsOut | None = Field(
        description="Requests per minute for one session (one IP gets twice that; "
        "`session` counts per IP only); null when rate limiting is off.",
        examples=[{"session": 10, "upload": 30, "write": 60, "read": 600}],
    )


class ReadyOut(BaseModel):
    status: str = Field(description='"ready" when the API can take work.', examples=["ready"])
    redis: bool = Field(description="Redis answers.", examples=[True])
    storage: bool = Field(description="Storage is writable.", examples=[True])
    disk: bool = Field(description="Free space is at least `MIN_FREE_SPACE`.", examples=[True])
    workers: int = Field(description="Live workers in the worker registry.", examples=[2])
    queues: dict[str, int] = Field(
        description="Live workers per queue; `fast` and `slow` are always present.",
        examples=[{"fast": 1, "slow": 1}],
    )
