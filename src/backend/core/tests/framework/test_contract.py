"""Every registered converter must satisfy these. New converters get them for free."""

import pytest

from convertly_core.framework import registry
from convertly_core.models import jobs

CLASSES = registry.classes()
ids = [c.name for c in CLASSES]


@pytest.mark.parametrize("cls", CLASSES, ids=ids)
def test_defaults_validate(cls):
    cls()


@pytest.mark.parametrize("cls", CLASSES, ids=ids)
def test_schema_builds_with_descriptions(cls):
    schema = cls.model_json_schema()
    assert schema["title"] == cls.name.upper()
    assert all(f.description for f in cls.model_fields.values())


@pytest.mark.parametrize("cls", CLASSES, ids=ids)
def test_metadata_is_classvar(cls):
    assert {"name", "sources", "targets", "requires"}.isdisjoint(cls.model_fields)


@pytest.mark.parametrize("cls", CLASSES, ids=ids)
def test_round_trip_through_union(cls):
    ta = jobs.converter_adapter()
    dumped = ta.dump_json(cls(), context={"reveal_secrets": True})
    assert ta.validate_json(dumped) == cls()


def test_pairs_unique():
    pairs = [(s, t) for c in CLASSES for s in c.sources for t in c.targets]
    assert len(pairs) == len(set(pairs))
