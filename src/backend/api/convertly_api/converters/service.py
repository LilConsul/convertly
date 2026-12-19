"""Converters from the registry, available when a live worker can run them."""

from typing import TYPE_CHECKING

from convertly_api.common.errors import NotFoundHttpError
from convertly_api.converters.schemas import (
    ConverterDetailOut,
    ConverterOut,
    ConvertersOut,
    converter_href,
)
from convertly_core.framework import registry
from convertly_core.framework.catalog import converter_categories
from convertly_core.infra.items import availability, worker_converters

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_core.framework.catalog import Availability
    from convertly_core.framework.converter import Converter


def _summary(cls: type[Converter], available: Availability) -> ConverterOut:
    reason = available(cls)
    return ConverterOut(
        name=cls.name,
        label=cls.display_label(),
        categories=converter_categories(cls),
        sources=sorted(cls.sources),
        targets=sorted(cls.targets),
        queue=cls.queue,
        available=reason is None,
        reason=reason,
        href=converter_href(cls.name),
    )


async def list_converters(redis: Redis) -> ConvertersOut:
    available = availability(await worker_converters(redis))
    return ConvertersOut(converters=[_summary(cls, available) for cls in registry.classes()])


async def get_converter(redis: Redis, name: str) -> ConverterDetailOut:
    cls = next((c for c in registry.classes() if c.name == name), None)
    if cls is None:
        raise NotFoundHttpError("Converter")
    available = availability(await worker_converters(redis))
    return ConverterDetailOut(
        **_summary(cls, available).model_dump(), options_schema=registry.describe(name)
    )
