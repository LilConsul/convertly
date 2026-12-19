"""Rendering for `convertly doctor`: the installation report and the converter requirements.

In a terminal (RICH) it is four rounded panels styled from rich-click's theme, like `--help` and
`convertly formats`. PLAIN is the borderless text scripts have always got, with `ok` / `!!`.
"""

from typing import TYPE_CHECKING

from rich.console import Group, RenderableType
from rich.text import Text

from convertly_cli.common.output import Mode
from convertly_cli.formats.render import _grid, _panel, _style
from convertly_core.install_hint import reinstall_command

if TYPE_CHECKING:
    from convertly_cli.doctor.command import Finding, InstallReport
    from convertly_cli.doctor.installation import Install, Package

_ORIGINS = {"setting": "from the settings", "path": "on PATH", "managed": "convertly install"}


def _source(install: Install) -> str:
    if install.editable_source is not None:
        return f"editable from {install.editable_source}"
    return "installed package"


def _package_state(p: Package) -> str:
    match p.problem:
        case "missing":
            return "missing"
        case "mismatch":
            return f"installed {p.installed}, wants {p.pinned}"
        case _:
            return str(p.installed)


def _optional(p: Package) -> str:
    return f"optional, {p.required_by}[{p.optional_extra}]" if p.optional_extra is not None else ""


def _cache_state(report: InstallReport) -> str:
    return "exists" if report.cache_exists else "not created yet"


def _found_name(f: Finding) -> str:
    return f"{f.req.label} {f.version}" if f.version is not None else f.req.label


def _where(f: Finding) -> str:
    if f.program is None:
        return ""
    return f"{_ORIGINS[f.program.origin]}: {f.program.path}"


def _fix_line(report: InstallReport) -> str:
    return f"{report.broken} package(s) to fix: {reinstall_command()}."


def _environment(install: Install) -> RenderableType:
    grid = _grid()
    grid.add_column(no_wrap=True, style=_style("style_option"))
    grid.add_column(overflow="fold", ratio=1)
    for name, value in (
        ("Version", install.version),
        ("Python", f"{install.python} ({install.executable})"),
        ("Environment", install.environment),
        ("Source", _source(install)),
    ):
        grid.add_row(Text(name), Text(value))
    return _panel(grid, "Environment")


def _packages(report: InstallReport) -> RenderableType:
    grid = _grid()
    grid.add_column(no_wrap=True)
    grid.add_column(no_wrap=True, style=_style("style_option"))
    grid.add_column(overflow="fold", ratio=1)
    for p in report.packages:
        bad = p.problem is not None
        state = Text(_package_state(p), style="red" if bad else "")
        if extra := _optional(p):
            state.append(f"  {extra}", style="dim")
        grid.add_row(
            Text("✗" if bad else "✓", style="red" if bad else "green"), Text(p.name), state
        )
    body: RenderableType = grid
    if report.broken:
        body = Group(grid, Text(_fix_line(report), style="red"))
    return _panel(body, "Python packages")


def _completion(report: InstallReport) -> RenderableType:
    grid = _grid()
    grid.add_column(no_wrap=True)
    grid.add_column(no_wrap=True, style=_style("style_option"))
    grid.add_column(overflow="fold", ratio=1)
    for c in report.shells:
        if not c.installed:
            grid.add_row(
                Text("✗", style="red"),
                Text(c.shell),
                Text("not installed (convertly completion install)", style="dim"),
            )
            continue
        detail = Text(f"script {c.script}")
        if c.hook_file is not None:
            detail.append(f", profile {c.hook_file}", style="dim")
        grid.add_row(Text("✓", style="green"), Text(c.shell), detail)
    grid.add_row(
        Text(""), Text("Cache"), Text(f"{report.cache} ({_cache_state(report)})", style="dim")
    )
    return _panel(grid, "Tab completion")


def _requirements(findings: list[Finding]) -> RenderableType:
    grid = _grid()
    grid.add_column(no_wrap=True)
    grid.add_column(no_wrap=True, style=_style("style_option"))
    grid.add_column(overflow="fold", ratio=1)
    for f in findings:
        if f.found:
            detail = Text(", ".join(f.converters), style="dim")
            if where := _where(f):
                detail.append(f"  ({where})", style="dim")
            grid.add_row(Text("✓", style="green"), Text(_found_name(f)), detail)
        else:
            grid.add_row(
                Text("✗", style="red"),
                Text(f.req.label),
                Text(f"missing: {f.req.missing_problem() or f.reason}", style="red"),
            )
            grid.add_row(Text(""), Text(""), Text(f"install: {f.req.install_hint()}"))
    return _panel(grid, "Requirements")


def _summary(findings: list[Finding], report: InstallReport) -> list[RenderableType]:
    missing = sum(not f.found for f in findings)
    out: list[RenderableType] = []
    if missing:
        line = Text(f"✗ {missing} missing", style="red")
        line.append(" (pass --strict to fail on it).", style="dim")
        out.append(line)
    elif not report.broken:
        out.append(Text("✓ All requirements found.", style="green"))
    if report.broken:
        out.append(Text(_fix_line(report), style="red"))
    return out


def _plain(findings: list[Finding], report: InstallReport) -> list[str]:
    good, bad = "ok", "!!"
    install = report.install
    lines = [
        "Convertly",
        f"Version: {install.version}",
        f"Python: {install.python} ({install.executable})",
        f"Environment: {install.environment}",
        f"Source: {_source(install)}",
        "",
        "Python packages",
    ]
    for p in report.packages:
        extra = f"  {_optional(p)}" if p.optional_extra is not None else ""
        if p.problem is None:
            lines.append(f"{good} {p.name} {p.installed}{extra}")
        else:
            lines.append(f"{bad} {p.name}  {_package_state(p)}{extra}")
    if report.broken:
        lines.append(_fix_line(report))
    lines += ["", "Tab completion"]
    for c in report.shells:
        if not c.installed:
            lines.append(f"{c.shell}: not installed (convertly completion install)")
            continue
        profile = f", profile {c.hook_file}" if c.hook_file is not None else ""
        lines.append(f"{c.shell}: installed, script {c.script}{profile}")
    lines += [f"Cache: {report.cache} ({_cache_state(report)})", "", "Requirements"]
    for f in findings:
        if f.found:
            where = f"  ({_where(f)})" if f.program is not None else ""
            lines.append(f"{good} {_found_name(f)}  {', '.join(f.converters)}{where}")
        else:
            lines.append(f"{bad} {f.req.label}  missing: {f.req.missing_problem() or f.reason}")
            lines.append(f"  install: {f.req.install_hint()}")
    missing = sum(not f.found for f in findings)
    if missing:
        lines.append(f"{missing} missing (pass --strict to fail on it).")
    else:
        lines.append("All requirements found.")
    return lines


def render_doctor(findings: list[Finding], report: InstallReport, mode: Mode) -> RenderableType:
    """The doctor report: four panels and a summary in RICH, the plain text lines otherwise."""
    if mode is Mode.RICH:
        return Group(
            _environment(report.install),
            _packages(report),
            _completion(report),
            _requirements(findings),
            *_summary(findings, report),
        )
    return Group(*(Text(line) for line in _plain(findings, report)))
