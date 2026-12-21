"""Test release selection without contacting GitHub."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from pandoc_builds import ASSETS, render


def test_pandoc_pins_only_supported_assets():
    assets = [
        {
            "name": f"pandoc-4.0-{suffix}",
            "browser_download_url": f"https://example.org/{suffix}",
            "size": 1234,
            "digest": "sha256:" + "ab" * 32,
        }
        for suffix in [*ASSETS.values(), "wasm.zip"]
    ]
    text = render("4.0", assets)
    assert text.count('program="pandoc"') == 5
    assert text.count("ab" * 32) == 5
    assert "wasm" not in text
    assert "windows-aarch64" not in text
    with pytest.raises(ValueError):
        render("4.0", assets[1:])
    assets[0]["digest"] = None
    with pytest.raises(ValueError, match="SHA-256"):
        render("4.0", assets)
