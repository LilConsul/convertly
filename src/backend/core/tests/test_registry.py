from typing import TYPE_CHECKING

import pytest

from convertly_core import registry

if TYPE_CHECKING:
    from pathlib import Path


def test_register_and_get():
    @registry.register("foo", "bar")
    def foo_to_bar(src: Path, dst: Path) -> None: ...

    assert registry.get("FOO", "bar") is foo_to_bar
    assert ("foo", "bar") in registry.supported()


def test_unknown_conversion_raises():
    with pytest.raises(ValueError, match="No converter"):
        registry.get("nope", "never")
