import pytest

from convertly_core.framework import registry


@pytest.fixture(autouse=True)
def _document_converter(monkeypatch, make_converter):
    """A converter png cannot reach (md, json -> html, pdf), so a filtered list differs from the full one."""
    registry.classes()  # load the real converters first, so _load() won't refill the copies
    monkeypatch.setattr(registry, "_by_name", dict(registry._by_name))
    monkeypatch.setattr(registry, "_by_pair", dict(registry._by_pair))
    registry.register(make_converter("fakedoc", {"md", "json"}, {"html", "pdf"}))
