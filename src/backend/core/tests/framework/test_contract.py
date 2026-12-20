"""Every registered converter must satisfy these. New converters get them for free."""

import pytest

from convertly_core.framework import registry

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


def test_pairs_unique():
    pairs = [pair for c in CLASSES for pair in c.pairs()]
    assert len(pairs) == len(set(pairs))
