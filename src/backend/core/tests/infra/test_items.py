import asyncio
import re
from typing import TYPE_CHECKING

import fakeredis

from convertly_core import __version__
from convertly_core.engine.batch import PairPlan
from convertly_core.infra.items import (
    NO_WORKER_REASON,
    Capabilities,
    availability,
    build_item,
    choose_queue,
    entry_file_id,
    plan_item,
)
from convertly_core.infra.records import (
    ConversionStatus,
    FileRecord,
    ProgressStage,
    reuse_key,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from pydantic import JsonValue


def checked(
    queue: str = "fast", converter: str = "image", options: dict[str, JsonValue] | None = None
) -> PairPlan[JsonValue]:
    return PairPlan(target="jpg", converter=converter, queue=queue, options=options or {})


def source(size: int = 10) -> FileRecord:
    return FileRecord(
        id="f1",
        owner="o",
        name="a.png",
        size=size,
        format="png",
        sha256="ab" * 32,
        created_at=1_000,
        expires_at=99_999_999_999_999,
        kind="upload",
    )


def test_choose_queue_prefers_a_queue_listing_the_converter() -> None:
    capable: Capabilities = {"fast": {"image"}, "slow": {"image"}}

    assert choose_queue(checked("fast"), 10, capable) == "fast"
    assert choose_queue(checked("slow"), 10, capable) == "slow"
    assert choose_queue(checked("fast"), settings.slow_queue_min_size, capable) == "slow"
    # The preferred queue's workers lack it, the other's have it.
    assert choose_queue(checked("fast"), 10, {"fast": set(), "slow": {"image"}}) == "slow"


def test_choose_queue_falls_back_to_unknown_queue() -> None:
    # No live workers, or an older worker that lists nothing: the preferred queue first.
    assert choose_queue(checked("fast"), 10, {}) == "fast"
    assert choose_queue(checked("slow"), 10, {}) == "slow"
    assert choose_queue(checked("fast"), 10, {"fast": set(), "slow": None}) == "slow"
    assert choose_queue(checked("fast"), 10, {"fast": None, "slow": set()}) == "fast"


def test_choose_queue_is_none_when_no_live_worker_has_the_converter() -> None:
    assert choose_queue(checked(), 10, {"fast": set(), "slow": {"other"}}) is None


def test_build_item_for_a_queue_is_queued() -> None:
    item = build_item(
        source(),
        checked(options={"quality": 80}),
        queue="fast",
        owner="o",
        now=5_000,
        request_id="req",
        key="k1",
    )

    assert re.fullmatch(r"[0-9a-f]{32}", item.id)
    assert item.stage is ProgressStage.QUEUED
    assert item.status is ConversionStatus.NOT_STARTED
    assert item.batch is None
    assert item.queue == "fast"
    assert item.request_id == "req"
    assert item.expires_at == 5_000 + settings.file_ttl_seconds * 1000
    assert (item.owner, item.source_file, item.source_format) == ("o", "f1", "png")
    assert (item.target, item.converter, item.options) == ("jpg", "image", {"quality": 80})
    assert item.reuse_key == "k1"


def test_build_item_for_a_batch_is_held() -> None:
    item = build_item(
        source(),
        checked(),
        queue="fast",
        owner="o",
        now=5_000,
        request_id=None,
        key="k1",
        batch="b",
    )

    assert item.stage is ProgressStage.HELD
    assert item.batch == "b"
    assert item.request_id is None


def test_plan_item_stores_the_reuse_key_it_looked_up() -> None:
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    planned = asyncio.run(
        plan_item(
            redis,
            source(),
            checked(options={"quality": 80}),
            owner="o",
            now=5_000,
            capable={},
            request_id=None,
        )
    )

    assert planned is not None
    assert not planned.reused
    assert planned.record.reuse_key == reuse_key(
        sha256="ab" * 32,
        target="jpg",
        options={"quality": 80},
        converter="image",
        version=__version__,
    )


def test_entry_file_id_is_stable_and_distinct() -> None:
    first = entry_file_id("b1", 0)

    assert re.fullmatch(r"[0-9a-f]{32}", first)
    assert entry_file_id("b1", 0) == first
    assert entry_file_id("b1", 1) != first
    assert entry_file_id("b2", 0) != first


def test_availability_follows_live_workers():
    from convertly_core.converters.image import ImageConverter
    from convertly_core.converters.webp import WebpConverter

    some = availability({"fast": {"image"}})
    assert some(ImageConverter) is None
    assert some(WebpConverter) == NO_WORKER_REASON
    unknown = availability({"fast": None})
    assert unknown(ImageConverter) is None
    assert unknown(WebpConverter) is None
    none = availability({})
    assert none(ImageConverter) == NO_WORKER_REASON
    assert none(WebpConverter) == NO_WORKER_REASON
