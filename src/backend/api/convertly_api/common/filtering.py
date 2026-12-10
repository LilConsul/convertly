"""Filters of a list route: repeatable query parameters matched against records.

A `FilterQuery` subclass declares each filter as ``list[X] | None``. A record matches when,
for every field that is set, its attribute is one of the values: OR within a field, AND
across fields; an unset field filters nothing. Domain checks of the values stay in the
subclass as Pydantic validators.
"""

from collections.abc import Mapping
from typing import ClassVar, override

from pydantic import BaseModel


class FilterQuery(BaseModel):
    """Base of a route's filters; take it (or a model joining it) as ``Annotated[..., Query()]``."""

    # Field name -> record attribute, for a filter not named like the attribute.
    record_attrs: ClassVar[Mapping[str, str]] = {}
    # The fields that are filters: those of FilterQuery subclasses, not of other bases.
    filter_fields: ClassVar[tuple[str, ...]] = ()

    @classmethod
    @override
    def __pydantic_init_subclass__(cls, **kwargs: object) -> None:
        super().__pydantic_init_subclass__(**kwargs)
        others = {
            name
            for base in cls.__mro__
            if issubclass(base, BaseModel) and not issubclass(base, FilterQuery)
            for name in base.model_fields
        }
        cls.filter_fields = tuple(name for name in cls.model_fields if name not in others)

    def matches(self, record: object) -> bool:
        """Whether `record` passes every filter that is set."""
        for name in self.filter_fields:
            values = getattr(self, name)
            if (
                values is not None
                and getattr(record, self.record_attrs.get(name, name)) not in values
            ):
                return False
        return True
