from dataclasses import dataclass
from typing import ClassVar

from pydantic import BaseModel

from convertly_api.common.filtering import FilterQuery


@dataclass
class Row:
    colour: str
    size: int
    kind: str = "plain"


class RowFilters(FilterQuery):
    colour: list[str] | None = None
    size: list[int] | None = None


class MappedFilters(FilterQuery):
    record_attrs: ClassVar = {"type": "kind"}

    type: list[str] | None = None


def test_unset_fields_match_everything():
    assert RowFilters().matches(Row("red", 1))
    assert RowFilters().matches(Row("blue", 9))


def test_values_of_one_field_are_or():
    filters = RowFilters(colour=["red", "blue"])

    assert filters.matches(Row("red", 1))
    assert filters.matches(Row("blue", 1))
    assert not filters.matches(Row("green", 1))


def test_fields_are_and():
    filters = RowFilters(colour=["red"], size=[1, 2])

    assert filters.matches(Row("red", 2))
    assert not filters.matches(Row("red", 3))
    assert not filters.matches(Row("blue", 2))


def test_field_maps_to_its_record_attribute():
    filters = MappedFilters(type=["special"])

    assert filters.matches(Row("red", 1, kind="special"))
    assert not filters.matches(Row("red", 1))


def test_filter_fields_are_the_declared_ones():
    assert RowFilters.filter_fields == ("colour", "size")


def test_fields_of_a_non_filter_base_are_not_filters():
    class Page(BaseModel):
        limit: int = 20

    class Query(Page, RowFilters):
        pass

    assert Query.filter_fields == ("colour", "size")
    assert Query(limit=5, colour=["red"]).matches(Row("red", 1))
