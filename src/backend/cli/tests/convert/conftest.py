from typing import TYPE_CHECKING

import pytest

from convertly_cli.convert import trash

if TYPE_CHECKING:
    from pathlib import Path


class FakeTrash:
    """Stands in for the system trash: moves files into a folder and records them."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.moved: list[Path] = []
        self.error: OSError | None = None

    def __call__(self, path: Path) -> None:
        if self.error is not None:
            raise self.error
        self.folder.mkdir(exist_ok=True)
        path.rename(self.folder / f"{len(self.moved)}-{path.name}")
        self.moved.append(path)

    def names(self) -> list[str]:
        return sorted(p.name for p in self.moved)


@pytest.fixture
def fake_trash(tmp_path, monkeypatch) -> FakeTrash:
    """Never touch the real trash in tests: `move_to_trash` moves into `tmp_path/.trash`."""
    fake = FakeTrash(tmp_path / ".trash")
    monkeypatch.setattr(trash, "move_to_trash", fake)
    return fake
