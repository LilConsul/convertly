import io
from pathlib import Path

from rich.console import Console, Group
from rich.panel import Panel

from convertly_cli.common.output import Mode
from convertly_cli.doctor.command import Finding, InstallReport
from convertly_cli.doctor.installation import Completion, Install, Package
from convertly_cli.doctor.render import render_doctor
from convertly_core.framework.programs import Found
from convertly_core.framework.requirements import Module, Program
from convertly_core.install_hint import reinstall_command

FFMPEG = Program("ffmpeg", managed=True)
FFMPEG_PATH = Path("/bin/ffmpeg")
GOOD = Package("rich", "==13.0.0", "13.0.0", "convertly-cli", None)
OPTIONAL_MISSING = Package("pillow", ">=10", None, "convertly-core", "image")
MISMATCH = Package("click", "==8.0", "7.0", "convertly-cli", None)


def text(renderable, width=400):
    buf = io.StringIO()
    Console(file=buf, width=width, no_color=True, highlight=False, legacy_windows=False).print(
        renderable
    )
    return buf.getvalue()


def ansi(renderable):
    buf = io.StringIO()
    Console(
        file=buf, width=400, force_terminal=True, color_system="standard", highlight=False
    ).print(renderable)
    return buf.getvalue()


def lines(renderable):
    return text(renderable).splitlines()


def make_report(*, packages=None, shells=None, editable=None, cache_exists=False):
    return InstallReport(
        install=Install("1.2.3", "3.14.0", "/py/bin/python", "/venv", editable),
        packages=[GOOD] if packages is None else packages,
        shells=[] if shells is None else shells,
        cache="/c/cache.json",
        cache_exists=cache_exists,
    )


def found_ffmpeg():
    return Finding(FFMPEG, ["a", "b"], None, "7.0", Found(FFMPEG_PATH, "path"))


def missing_ffmpeg():
    return Finding(
        FFMPEG, ["a"], "ffmpeg not found on PATH (install: convertly install ffmpeg)", None
    )


def test_rich_is_a_group_of_four_panels_in_order():
    out = render_doctor([found_ffmpeg()], make_report(), Mode.RICH)
    assert isinstance(out, Group)
    panels = [r for r in out.renderables if isinstance(r, Panel)]
    assert [p.title for p in panels] == [
        "Environment",
        "Python packages",
        "Tab completion",
        "Requirements",
    ]


def test_rich_environment_grid():
    out = text(render_doctor([], make_report(editable="/src/convertly"), Mode.RICH))
    for expected in (
        "Version",
        "1.2.3",
        "3.14.0 (/py/bin/python)",
        "/venv",
        "editable from /src/convertly",
    ):
        assert expected in out
    assert "installed package" in text(render_doctor([], make_report(), Mode.RICH))


def test_rich_packages_marked_and_coloured():
    out = render_doctor([], make_report(packages=[GOOD, OPTIONAL_MISSING, MISMATCH]), Mode.RICH)
    body = lines(out)
    assert any("✓" in line and "rich" in line and "13.0.0" in line for line in body)
    assert any(
        "✗" in line and "pillow" in line and "missing" in line and "optional" in line
        for line in body
    )
    assert any("✗" in line and "installed 7.0, wants 8.0" in line for line in body)
    assert f"1 package(s) to fix: {reinstall_command()}." in text(out)
    colours = ansi(out)
    assert "\x1b[32m✓" in colours
    assert "\x1b[31m✗" in colours


def test_rich_no_package_warning_when_healthy():
    assert "to fix" not in text(render_doctor([found_ffmpeg()], make_report(), Mode.RICH))


def test_rich_brackets_are_not_markup():
    out = text(render_doctor([], make_report(packages=[OPTIONAL_MISSING]), Mode.RICH))
    assert "convertly-core[image]" in out


def test_rich_tab_completion():
    shells = [
        Completion("bash", "/s/bash", script_exists=True, hook_file="/home/.bashrc"),
        Completion("zsh", "/s/zsh", script_exists=False, hook_file=None),
    ]
    out = text(render_doctor([], make_report(shells=shells), Mode.RICH))
    for expected in (
        "bash",
        "/s/bash",
        "/home/.bashrc",
        "zsh",
        "convertly completion install",
        "/c/cache.json",
        "not created yet",
    ):
        assert expected in out
    assert "exists" in text(render_doctor([], make_report(cache_exists=True), Mode.RICH))


def test_rich_requirements_found_and_missing():
    out = render_doctor([found_ffmpeg(), missing_ffmpeg()], make_report(), Mode.RICH)
    body = lines(out)
    assert any(
        all(s in line for s in ("✓", "ffmpeg 7.0", "a, b", "on PATH", str(FFMPEG_PATH)))
        for line in body
    )
    assert any(
        "✗" in line and "ffmpeg" in line and "missing: ffmpeg not found" in line for line in body
    )
    assert any("install: convertly install ffmpeg" in line for line in body)


def test_rich_summary_all_found():
    out = lines(render_doctor([found_ffmpeg()], make_report(), Mode.RICH))
    assert "✓ All requirements found." in out[-1]
    assert "\x1b[32m✓ All requirements found." in ansi(
        render_doctor([found_ffmpeg()], make_report(), Mode.RICH)
    )


def test_rich_summary_missing():
    out = render_doctor([missing_ffmpeg()], make_report(), Mode.RICH)
    body = lines(out)
    assert "✗ 1 missing (pass --strict to fail on it)." in body[-1]
    assert not any("All requirements found" in line for line in body)


def test_rich_summary_broken_packages():
    out = render_doctor([found_ffmpeg()], make_report(packages=[MISMATCH]), Mode.RICH)
    body = lines(out)
    assert f"1 package(s) to fix: {reinstall_command()}." in body[-1]
    assert not any("All requirements found" in line for line in body)


def test_plain_matches_legacy_text():
    shells = [
        Completion("bash", "/s/bash", script_exists=True, hook_file="/home/.bashrc"),
        Completion("zsh", "/s/zsh", script_exists=False, hook_file=None),
    ]
    report = make_report(
        packages=[GOOD, OPTIONAL_MISSING, MISMATCH], shells=shells, editable="/src/convertly"
    )
    findings = [
        found_ffmpeg(),
        missing_ffmpeg(),
        Finding(Module("json", extra="none"), ["x"], None, "2"),
    ]
    out = render_doctor(findings, report, Mode.PLAIN)
    assert isinstance(out, Group)
    assert [str(r) for r in out.renderables] == [
        "Convertly",
        "Version: 1.2.3",
        "Python: 3.14.0 (/py/bin/python)",
        "Environment: /venv",
        "Source: editable from /src/convertly",
        "",
        "Python packages",
        "ok rich 13.0.0",
        "!! pillow  missing  optional, convertly-core[image]",
        "!! click  installed 7.0, wants 8.0",
        f"1 package(s) to fix: {reinstall_command()}.",
        "",
        "Tab completion",
        "bash: installed, script /s/bash, profile /home/.bashrc",
        "zsh: not installed (convertly completion install)",
        "Cache: /c/cache.json (not created yet)",
        "",
        "Requirements",
        f"ok ffmpeg 7.0  a, b  (on PATH: {FFMPEG_PATH})",
        "!! ffmpeg  missing: ffmpeg not found on PATH (install: convertly install ffmpeg)",
        "ok json 2  x",
        "1 missing (pass --strict to fail on it).",
    ]


def test_plain_all_found():
    out = render_doctor([found_ffmpeg()], make_report(), Mode.PLAIN)
    assert isinstance(out, Group)
    assert str(out.renderables[-1]) == "All requirements found."
