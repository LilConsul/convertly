from dataclasses import dataclass, field

import pytest


@dataclass
class MemoryRegistry:
    """The registry in a dict. Key names compare without case, like Windows does."""

    _names: dict[str, str] = field(default_factory=dict)  # folded path -> path as written
    _values: dict[str, dict[str, str]] = field(default_factory=dict)  # folded path -> values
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
        return list(self._values.get(key.casefold(), {}))

    def has_values(self, key: str) -> bool:
        return bool(self._values.get(key.casefold()))

    def set_value(self, key: str, name: str, text: str) -> None:
        self._make(key)
        self._values[key.casefold()][name] = text

    def delete_value(self, key: str, name: str) -> None:
        self._values[key.casefold()].pop(name, None)

    def delete(self, key: str) -> None:
        if self.fail_delete:
            raise OSError("access denied")
        assert not self.subkeys(key), f"{key} still has subkeys"
        del self._names[key.casefold()]
        del self._values[key.casefold()]

    def changed(self) -> None:
        self.notified += 1

    def snapshot(self) -> dict[str, dict[str, str]]:
        return {self._names[k]: dict(v) for k, v in self._values.items()}


@pytest.fixture
def registry() -> MemoryRegistry:
    return MemoryRegistry()
