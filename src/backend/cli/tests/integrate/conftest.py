import os
from dataclasses import dataclass, field
from pathlib import Path

import pytest


@dataclass
class MemoryRegistry:
    """The registry in a dict. Key names compare without case, like Windows does."""

    _names: dict[str, str] = field(default_factory=dict)  # folded path -> path as written
    # folded path -> folded value name -> (name as written, text)
    _values: dict[str, dict[str, tuple[str, str]]] = field(default_factory=dict)
    fail_delete: bool = False
    notified: int = 0

    def _make(self, key: str) -> None:
        parts = key.split("\\")
        for i in range(1, len(parts) + 1):
            path = "\\".join(parts[:i])
            self._names.setdefault(path.casefold(), path)
            self._values.setdefault(path.casefold(), {})

    def exists(self, key: str) -> bool:
        return key.casefold() in self._names

    def subkeys(self, key: str) -> list[str]:
        prefix = key.casefold() + "\\"
        return [
            name.rsplit("\\", 1)[1]
            for folded, name in self._names.items()
            if folded.startswith(prefix) and "\\" not in folded[len(prefix) :]
        ]

    def values(self, key: str) -> list[str]:
        return [name for name, _ in self._values.get(key.casefold(), {}).values()]

    def has_values(self, key: str) -> bool:
        return bool(self._values.get(key.casefold()))

    def set_value(self, key: str, name: str, text: str) -> None:
        self._make(key)
        named = self._values[key.casefold()]
        written = named.get(name.casefold(), (name, ""))[0]  # an existing name keeps its spelling
        named[name.casefold()] = (written, text)

    def delete_value(self, key: str, name: str) -> None:
        self._values.get(key.casefold(), {}).pop(name.casefold(), None)

    def delete(self, key: str) -> None:
        if self.fail_delete:
            raise OSError("access denied")
        if not self.exists(key):
            raise FileNotFoundError(key)
        assert not self.subkeys(key), f"{key} still has subkeys"
        del self._names[key.casefold()]
        del self._values[key.casefold()]

    def changed(self) -> None:
        self.notified += 1

    def snapshot(self) -> dict[str, dict[str, str]]:
        return {self._names[k]: dict(v.values()) for k, v in self._values.items()}


@pytest.fixture
def registry() -> MemoryRegistry:
    return MemoryRegistry()


@dataclass
class FakeIntegration:
    """An `Integration` in memory: `menu` is what the system shows, `planned` what it should show."""

    planned: dict[str, dict[str, str]]
    menu: dict[str, dict[str, str]] | None = None
    writes: int = 0
    error: Exception | None = None

    def entries(self) -> dict[str, dict[str, str]]:
        return self.planned

    def write(self, values: dict[str, dict[str, str]]) -> None:
        if self.error is not None:
            raise self.error
        self.writes += 1
        self.menu = values

    def remove(self) -> list[str]:
        if self.error is not None:
            raise self.error
        removed = [] if self.menu is None else list(self.menu)
        self.menu = None
        return removed

    def present(self) -> bool:
        return self.menu is not None


@pytest.fixture
def in_use(monkeypatch) -> set[str]:
    """Names of files that cannot be deleted, as when another process on Windows has them open."""
    names: set[str] = set()
    unlink, os_unlink = Path.unlink, os.unlink

    def refuse(path) -> None:
        if Path(path).name in names:
            raise PermissionError(13, "The file is in use", str(path))

    def path_unlink(self, *, missing_ok=False):
        refuse(self)
        unlink(self, missing_ok=missing_ok)

    def plain_unlink(path, **kwargs):  # what `shutil.rmtree` calls
        refuse(path)
        os_unlink(path, **kwargs)

    monkeypatch.setattr(Path, "unlink", path_unlink)
    monkeypatch.setattr(os, "unlink", plain_unlink)
    return names


@pytest.fixture
def menu() -> FakeIntegration:
    return FakeIntegration({"jpg": {"01png": "PNG"}})
