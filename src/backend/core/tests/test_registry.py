from pathlib import Path

import pytest

from convertly_core import registry


def test_register_and_get():
    @registry.register("foo", "bar")
    def foo_to_bar(src: Path, dst: Path) -> None: ...

    assert registry.get("FOO", "bar") is foo_to_bar
    assert ("foo", "bar") in registry.supported()


def test_unknown_conversion_raises():
    with pytest.raises(ValueError):
        registry.get("nope", "never")
