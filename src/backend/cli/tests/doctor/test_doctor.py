import json
import re

import pytest

from cli.tests.conftest import run, run_main
from convertly_cli.doctor import installation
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


@pytest.fixture(autouse=True)
def _no_real_completions(monkeypatch):
    """Doctor reads the real shell profiles for Tab completion, which takes seconds; skip that.

    `fixed_install` replaces this with its own completion facts.
    """
    monkeypatch.setattr(installation, "completions", lambda: ([], "/c/cache.json", False))


@pytest.fixture
def needs(isolated_registry, make_converter, monkeypatch):  # noqa: ARG001 - registers into it
    """Register a converter that needs `req`; a Program is looked up on a PATH without it."""

    def register(req):
        registry.register(make_converter("fake", {"txt"}, {"md"}, requires=(req,)))
        if isinstance(req, Program):
            monkeypatch.setattr("convertly_core.framework.requirements.locate", lambda _: None)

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


@pytest.fixture
def fixed_install(monkeypatch):
    """Doctor's installation facts, replaced so the output does not depend on this machine."""
    from convertly_cli.doctor import installation
    from convertly_cli.doctor.installation import Completion, Install, Package

    monkeypatch.setattr(
        installation,
        "install",
        lambda: Install("1.2.3", "3.14.0", "/py/bin/python", "/py", "/src/convertly"),
    )
    pkgs = [
        Package("click", "==8.5.1", "8.5.1", "convertly-cli", None),
        Package("questionary", "==2.1.1", None, "convertly-cli", None),
        Package("rich", "==15.0.0", "14.0.0", "convertly-cli", None),
        Package("numpy", "==2.5.5", None, "convertly-core", "image"),
    ]
    monkeypatch.setattr(installation, "packages", lambda: pkgs)
    shells = [
        Completion("bash", "/d/completion.bash", script_exists=True, hook_file="/home/.bashrc"),
        Completion("zsh", "/d/completion.zsh", script_exists=False, hook_file=None),
    ]
    monkeypatch.setattr(installation, "completions", lambda: (shells, "/c/cache.json", False))
    return pkgs


def test_doctor_shows_sections_in_order(fixed_install, needs):  # noqa: ARG001
    needs(Module("json", extra="none"))
    out = run("doctor", "--no-color").stdout
    order = [
        "Convertly",
        "editable from /src/convertly",
        "Python packages",
        "ok click 8.5.1",
        "!! questionary  missing",
        "!! rich  installed 14.0.0, wants 15.0.0",
        "!! numpy  missing  optional, convertly-core[image]",
        "Tab completion",
        "bash: installed, script /d/completion.bash, profile /home/.bashrc",
        "zsh: not installed (convertly completion install)",
        "Cache: /c/cache.json (not created yet)",
        "Requirements",
        "All requirements found.",
    ]
    positions = [out.index(text) for text in order]
    assert positions == sorted(positions)


def test_doctor_installed_package_says_so(fixed_install, monkeypatch):  # noqa: ARG001
    from convertly_cli.doctor.installation import Install

    monkeypatch.setattr(
        installation, "install", lambda: Install("1.2.3", "3.14.0", "/py/bin/python", "/py", None)
    )
    assert "Source: installed package" in run("doctor", "--no-color").stdout


def test_doctor_json_has_install_packages_completion(fixed_install, needs):  # noqa: ARG001
    needs(Module("json", extra="none"))
    body = json.loads(run_main("doctor", "--json").stdout)
    assert body["ok"] is False
    assert body["convertly"]["version"] == "1.2.3"
    assert body["convertly"]["editable_source"] == "/src/convertly"
    by_name = {p["name"]: p for p in body["packages"]}
    assert by_name["rich"]["problem"] == "mismatch"
    assert by_name["questionary"]["problem"] == "missing"
    assert by_name["click"]["problem"] is None
    assert by_name["numpy"]["optional_extra"] == "image"
    shells = {s["shell"]: s for s in body["completion"]["shells"]}
    assert shells["bash"]["installed"] is True
    assert shells["zsh"]["hook_file"] is None
    assert body["completion"]["cache"] == "/c/cache.json"
    assert body["completion"]["cache_exists"] is False


def test_doctor_strict_exit_5_on_mismatch(monkeypatch, needs):
    from convertly_cli.doctor.installation import Package

    needs(Module("json", extra="none"))
    bad = [Package("rich", "==15.0.0", "14.0.0", "convertly-cli", None)]
    monkeypatch.setattr(installation, "packages", lambda: bad)
    assert run_main("doctor").exit_code == 0
    assert run_main("doctor", "--strict").exit_code == 5


def test_doctor_strict_ignores_missing_optional_package(monkeypatch, needs):
    from convertly_cli.doctor.installation import Package

    needs(Module("json", extra="none"))
    optional = [Package("numpy", "==2.5.5", None, "convertly-core", "image")]
    monkeypatch.setattr(installation, "packages", lambda: optional)
    assert run_main("doctor", "--strict").exit_code == 0


def test_doctor_shows_where_a_program_is(needs, monkeypatch, tmp_path):
    from convertly_core.framework.programs import Found

    needs(FFMPEG)
    program = tmp_path / "ffmpeg"
    monkeypatch.setattr(
        "convertly_core.framework.requirements.locate", lambda _: Found(program, "managed")
    )
    monkeypatch.setattr(Program, "version", lambda _: "ffmpeg version 9.0.2")
    assert f"ok ffmpeg ffmpeg version 9.0.2  fake  (convertly install: {program})" in (
        run("doctor", "--no-color").stdout
    )
    (row,) = json.loads(run_main("doctor", "--json").stdout)["requirements"]
    assert (row["path"], row["origin"]) == (str(program), "managed")


def test_doctor_rich_renders_four_styled_panels(fixed_install, needs, monkeypatch):  # noqa: ARG001
    from convertly_cli.common.output import Mode
    from convertly_cli.doctor import command

    needs(Module("json", extra="none"))
    monkeypatch.setattr(command, "choose_mode", lambda **_: Mode.RICH)
    monkeypatch.setenv("FORCE_COLOR", "1")
    raw = run("doctor").stdout
    out = re.sub(r"\x1b\[[0-9;]*m", "", raw)
    titles = ("Environment", "Python packages", "Tab completion", "Requirements")
    matches = [re.search(rf"[╭┌+]─ {title} ", out) for title in titles]  # corner varies by terminal
    assert all(matches)
    positions = [m.start() for m in matches if m]
    assert positions == sorted(positions)
    assert "\x1b[" in raw  # coloured, not plain text
    assert "✗" in out
    assert "package(s) to fix" in out
    assert "ok click" not in out
