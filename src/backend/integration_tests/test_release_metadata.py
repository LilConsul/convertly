import tomllib
from pathlib import Path

import pytest

import convertly_core

BACKEND = Path(__file__).parents[1]
REPO = BACKEND.parents[1]


def project(member):
    return tomllib.loads((BACKEND / member / "pyproject.toml").read_text("utf-8"))["project"]


def test_cli_and_core_share_one_version():
    version = convertly_core.__version__
    assert project("core")["version"] == version
    assert project("cli")["version"] == version
    assert f"convertly-core[all]=={version}" in project("cli")["dependencies"]


def test_license_copies_are_identical():
    text = (REPO / "LICENSE").read_text("utf-8")
    assert text.startswith("MIT License")
    for member in ("core", "cli"):
        assert (BACKEND / member / "LICENSE").read_text("utf-8") == text


def test_both_packages_have_pypi_metadata():
    for member in ("core", "cli"):
        meta = project(member)
        assert meta["license"] == "MIT"
        assert meta["license-files"] == ["LICENSE"]
        assert meta["readme"] == "README.md"
        assert meta["urls"]["Repository"] == "https://github.com/LilConsul/convertly"


def test_package_readmes_use_absolute_links():
    for member in ("core", "cli"):
        text = (BACKEND / member / "README.md").read_text("utf-8")
        assert text.count("](") == text.count("](https://")


@pytest.mark.parametrize(
    "page",
    [
        "README.md",
        "docs/cli/README.md",
        "docs/cli/doctor.md",
        "src/backend/cli/README.md",
        ".github/workflows/release.yml",
    ],
)
def test_uv_install_commands_name_the_python_version(page):
    """Without it uv may pick a newer Python: it ignores the upper bound of `requires-python`."""
    text = (REPO / page).read_text("utf-8")
    assert "uv tool install" in text
    assert text.count("uv tool install") == text.count("uv tool install --python 3.14 ")
