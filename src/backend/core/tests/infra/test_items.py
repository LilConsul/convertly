import re

import pytest

from convertly_core import MissingToolError, __version__
from convertly_core.engine.conversion import CheckedConversion
from convertly_core.infra.items import (
    Capabilities,
    build_item,
    choose_queue,
    entry_file_id,
)
from convertly_core.infra.records import (
    ConversionStatus,
    FileRecord,
    ProgressStage,
    reuse_key,
)
from convertly_core.settings import settings


def checked(queue: str = "fast", converter: str = "image") -> CheckedConversion:
    return CheckedConversion(target="jpg", converter=converter, queue=queue, options={})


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


def test_choose_queue_raises_missing_tool() -> None:
    with pytest.raises(MissingToolError, match="No worker can run image right now"):
        choose_queue(checked(), 10, {"fast": set(), "slow": {"other"}})


def test_build_item_for_a_queue_is_queued() -> None:
    item = build_item(
        source(),
        checked(),
        {"quality": 80},
        owner="o",
        now=5_000,
        capable={},
        request_id="req",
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
    assert item.reuse_key == reuse_key(
        sha256="ab" * 32,
        target="jpg",
        options={"quality": 80},
        converter="image",
        version=__version__,
    )


def test_build_item_for_a_batch_is_held() -> None:
    item = build_item(
        source(), checked(), {}, owner="o", now=5_000, capable={}, request_id=None, batch="b"
    )

    assert item.stage is ProgressStage.HELD
    assert item.batch == "b"
    assert item.request_id is None


def test_build_item_raises_missing_tool() -> None:
    with pytest.raises(MissingToolError):
        build_item(
            source(),
            checked(),
            {},
            owner="o",
            now=5_000,
            capable={"fast": set(), "slow": set()},
            request_id=None,
        )


def test_entry_file_id_is_stable_and_distinct() -> None:
    first = entry_file_id("b1", 0)

    assert re.fullmatch(r"[0-9a-f]{32}", first)
    assert entry_file_id("b1", 0) == first
    assert entry_file_id("b1", 1) != first
    assert entry_file_id("b2", 0) != first
