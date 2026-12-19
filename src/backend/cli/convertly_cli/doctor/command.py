"""`convertly doctor`: check every requirement of every converter and say how to install the rest."""

import json
import os
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

import click
import rich_click

from convertly_cli.common.exit_codes import exit_status
from convertly_cli.common.output import Mode, choose_mode, show
from convertly_cli.doctor import installation
from convertly_core.errors import ErrorCode
from convertly_core.framework import registry
from convertly_core.framework.requirements import Program, Requirement, check
from convertly_core.install_hint import reinstall_command

if TYPE_CHECKING:
    from convertly_cli.doctor.installation import Completion, Install, Package
    from convertly_core.framework.programs import Found


_ORIGINS = {"setting": "from the settings", "path": "on PATH", "managed": "convertly install"}


@dataclass(frozen=True, slots=True)
class Finding:
    """One requirement, checked: what it is, who needs it and what was found."""

    req: Requirement
    converters: list[str]
    reason: str | None
    version: str | None
    program: Found | None = None  # where a program is; None for a module or a missing program

    @property
    def found(self) -> bool:
        return self.reason is None


def _findings() -> list[Finding]:
    out: list[Finding] = []
    for req, users in registry.requirement_users().items():
        reason = check(req)
        version = req.version() if reason is None else None
        program = req.locate() if isinstance(req, Program) and reason is None else None
        out.append(Finding(req, users, reason, version, program))
    return out


@dataclass(frozen=True, slots=True)
class InstallReport:
    """What `doctor` found about the installation, apart from the converter requirements."""

    install: Install
    packages: list[Package]
    shells: list[Completion]
    cache: str
    cache_exists: bool

    @property
    def broken(self) -> int:
        """How many packages `--strict` fails on."""
        return sum(p.blocking for p in self.packages)


def _report() -> InstallReport:
    shells, cache, cache_exists = installation.completions()
    return InstallReport(
        installation.install(), installation.packages(), shells, cache, cache_exists
    )


def _healthy(findings: list[Finding], report: InstallReport) -> bool:
    """Whether nothing is missing or mismatched: `ok` in the JSON, and what `--strict` checks."""
    return all(f.found for f in findings) and not report.broken


def _package_row(p: Package) -> dict[str, object]:
    return {
        "name": p.name,
        "wanted": p.wanted,
        "installed": p.installed,
        "required_by": p.required_by,
        "optional_extra": p.optional_extra,
        "problem": p.problem,
    }


def _json(findings: list[Finding], report: InstallReport) -> dict[str, object]:
    rows: list[dict[str, object]] = []
    for f in findings:
        row: dict[str, object] = {
            "name": f.req.label,
            "kind": f.req.kind,
            "found": f.found,
            "version": f.version,
            "converters": f.converters,
        }
        if not f.found:
            row["install"] = f.req.install_hint()
        if f.program is not None:
            row["path"] = str(f.program.path)
            row["origin"] = f.program.origin
        rows.append(row)
    return {
        "ok": _healthy(findings, report),
        "convertly": {
            "version": report.install.version,
            "python": report.install.python,
            "executable": report.install.executable,
            "environment": report.install.environment,
            "editable_source": report.install.editable_source,
        },
        "packages": [_package_row(p) for p in report.packages],
        "completion": {
            "shells": [
                {
                    "shell": c.shell,
                    "installed": c.installed,
                    "script": c.script,
                    "script_exists": c.script_exists,
                    "hook_file": c.hook_file,
                }
                for c in report.shells
            ],
            "cache": report.cache,
            "cache_exists": report.cache_exists,
        },
        "requirements": rows,
    }


def _install_lines(install: Install) -> list[str]:
    source = (
        f"editable from {install.editable_source}"
        if install.editable_source is not None
        else "installed package"
    )
    return [
        f"Version: {install.version}",
        f"Python: {install.python} ({install.executable})",
        f"Environment: {install.environment}",
        f"Source: {source}",
    ]


def _package_line(p: Package, good: str, bad: str) -> str:
    optional = (
        f"  optional, {p.required_by}[{p.optional_extra}]" if p.optional_extra is not None else ""
    )
    match p.problem:
        case "missing":
            return f"{bad} {p.name}  missing{optional}"
        case "mismatch":
            return f"{bad} {p.name}  installed {p.installed}, wants {p.pinned}{optional}"
        case _:
            return f"{good} {p.name} {p.installed}{optional}"


def _completion_lines(report: InstallReport) -> list[str]:
    lines = []
    for c in report.shells:
        if not c.installed:
            lines.append(f"{c.shell}: not installed (convertly completion install)")
            continue
        profile = f", profile {c.hook_file}" if c.hook_file is not None else ""
        lines.append(f"{c.shell}: installed, script {c.script}{profile}")
    state = "exists" if report.cache_exists else "not created yet"
    lines.append(f"Cache: {report.cache} ({state})")
    return lines


def _text(findings: list[Finding], mode: Mode, report: InstallReport) -> list[str]:
    rich = mode is Mode.RICH
    good, bad = ("✓", "✗") if rich else ("ok", "!!")
    lines: list[str] = ["Convertly", *_install_lines(report.install), ""]
    lines += ["Python packages", *(_package_line(p, good, bad) for p in report.packages)]
    if report.broken:
        lines.append(f"{report.broken} package(s) to fix: {reinstall_command()}.")
    lines += ["", "Tab completion", *_completion_lines(report), "", "Requirements"]
    for f in findings:
        if f.found:
            name = f"{f.req.label} {f.version}" if f.version is not None else f.req.label
            where = (
                f"  ({_ORIGINS[f.program.origin]}: {f.program.path})"
                if f.program is not None
                else ""
            )
            lines.append(f"{good} {name}  {', '.join(f.converters)}{where}")
        else:
            lines.append(f"{bad} {f.req.label}  missing: {f.reason}")
            lines.append(f"  install: {f.req.install_hint()}")
    missing = sum(not f.found for f in findings)
    if missing:
        lines.append(f"{missing} missing (pass --strict to fail on it).")
    else:
        lines.append("All requirements found.")
    return lines


@click.command(cls=rich_click.RichCommand)
@click.option(
    "--strict", is_flag=True, help="Exit with status 5 when a requirement or package is missing."
)
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON on stdout.")
@click.option("--no-color", is_flag=True, help="Print without colour or escapes.")
@click.pass_context
def doctor(ctx: click.Context, *, strict: bool, as_json: bool, no_color: bool) -> None:
    """Check the installation, the tools and Python modules the converters need.

    Shows the version, environment and Python packages (flagging a missing or mismatched one),
    and where Tab completion is installed. Then lists every requirement with its version and
    the converters that use it. A missing one comes with the command that installs it. A
    missing tool only disables its converters, so the exit status is 0 unless --strict is given.
    """
    mode = choose_mode(
        json=as_json, quiet=False, no_color=no_color, isatty=sys.stdout.isatty(), env=os.environ
    )
    findings = _findings()
    report = _report()
    if mode is Mode.JSON:
        click.echo(json.dumps(_json(findings, report)))
    else:
        show(_text(findings, mode, report), mode, soft_wrap=True)
    if strict and not _healthy(findings, report):
        ctx.exit(exit_status(ErrorCode.MISSING_TOOL))
