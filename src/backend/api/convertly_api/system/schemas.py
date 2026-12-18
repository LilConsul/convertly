"""Response models of the public system reads."""

from pydantic import BaseModel, Field

from convertly_core.framework.catalog_schemas import Catalog


class HealthOut(BaseModel):
    status: str = Field(description='"ok" when the API is up.', examples=["ok"])


class FormatsOut(Catalog):
    """Every registered conversion and every converter's options.

    `available` on a target says whether a live worker can run it now.
    """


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
