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


@pytest.mark.parametrize("member", ["core", "cli"])
def test_published_packages_have_no_upper_python_bound(member):
    """The uv installer ignores one and picks a newer Python anyway, so CI tests that Python too."""
    meta = project(member)
    assert meta["requires-python"] == ">=3.14"
    assert "Programming Language :: Python :: 3.14" in meta["classifiers"]
    assert "Programming Language :: Python :: 3.15" in meta["classifiers"]


@pytest.mark.parametrize("member", ["api", "worker", "scheduler"])
def test_services_stay_on_one_python(member):
    assert project(member)["requires-python"] == "==3.14.*"
