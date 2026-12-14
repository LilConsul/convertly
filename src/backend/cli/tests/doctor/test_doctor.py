import json

import pytest

from cli.tests.conftest import run, run_main
from convertly_core.framework import registry
from convertly_core.framework.requirements import Module, Program

FFMPEG = Program(
    "ffmpeg",
    install=(
        ("windows", "winget install ffmpeg"),
        ("macos", "brew install ffmpeg"),
        ("linux", "sudo apt install ffmpeg"),
    ),
)
INSTALL_COMMANDS = ("winget install ffmpeg", "brew install ffmpeg", "sudo apt install ffmpeg")


@pytest.fixture
def needs(isolated_registry, make_converter, monkeypatch):  # noqa: ARG001 - registers into it
    """Register a converter that needs `req`; a Program is looked up on a PATH without it."""

    def register(req):
        registry.register(make_converter("fake", {"txt"}, {"md"}, requires=(req,)))
        if isinstance(req, Program):
            monkeypatch.setattr(
                "convertly_core.framework.requirements.shutil.which", lambda _: None
            )

    return register


def test_doctor_lists_pillow_with_version():
    r = run("doctor", "--no-color")
    assert r.exit_code == 0
    line = next(line for line in r.stdout.splitlines() if "Pillow" in line)
    assert line.startswith("ok Pillow ")
    assert "image" in line


def test_doctor_names_missing_program_and_install_command(needs):
    needs(FFMPEG)
    r = run("doctor", "--no-color")
    assert "ffmpeg" in r.stdout
    assert any(f"install: {c}" in r.stdout for c in INSTALL_COMMANDS)
    assert "1 missing (pass --strict to fail on it)." in r.stdout


def test_doctor_exit_0_when_missing(needs):
    needs(FFMPEG)
    assert run_main("doctor").exit_code == 0


def test_doctor_strict_exit_5_when_missing(needs):
    needs(FFMPEG)
    assert run_main("doctor", "--strict").exit_code == 5


def test_doctor_strict_exit_0_when_complete(needs):
    needs(Module("json", extra="none"))
    r = run_main("doctor", "--strict")
    assert r.exit_code == 0
    assert "All requirements found." in r.stdout


def test_doctor_json_shape(needs):
    needs(FFMPEG)
    body = json.loads(run_main("doctor", "--json").stdout)
    assert body["ok"] is False
    (row,) = body["requirements"]
    assert row["name"] == "ffmpeg"
    assert row["kind"] == "program"
    assert row["found"] is False
    assert row["version"] is None
    assert row["converters"] == ["fake"]
    assert row["install"] in INSTALL_COMMANDS


def test_doctor_json_omits_install_when_found():
    body = json.loads(run_main("doctor", "--json").stdout)
    pillow = next(r for r in body["requirements"] if r["name"] == "Pillow")
    assert pillow["found"] is True
    assert pillow["version"]
    assert "install" not in pillow
