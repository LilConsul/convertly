"""`convertly doctor`: check every requirement of every converter and say how to install the rest."""

import json
import os
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

import click
import rich_click

from convertly_cli.common.exit_codes import exit_status
from convertly_cli.common.output import Mode, choose_mode
from convertly_cli.formats.render import show
from convertly_core.framework import registry
from convertly_core.framework.requirements import Requirement, check

if TYPE_CHECKING:
    from rich.console import RenderableType


@dataclass(frozen=True, slots=True)
class Finding:
    """One requirement, checked: what it is, who needs it and what was found."""

    req: Requirement
    converters: list[str]
    reason: str | None
    version: str | None

    @property
    def found(self) -> bool:
        return self.reason is None


def _findings() -> list[Finding]:
    out: list[Finding] = []
    for req, users in registry.requirement_users().items():
        reason = check(req)
        out.append(Finding(req, users, reason, req.version() if reason is None else None))
    return out


def _json(findings: list[Finding]) -> dict[str, object]:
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
        rows.append(row)
    return {"ok": all(f.found for f in findings), "requirements": rows}


def _text(findings: list[Finding], mode: Mode) -> list[RenderableType | str]:
    rich = mode is Mode.RICH
    good, bad = ("✓", "✗") if rich else ("ok", "!!")
    lines: list[RenderableType | str] = []
    for f in findings:
        if f.found:
            name = f"{f.req.label} {f.version}" if f.version is not None else f.req.label
            lines.append(f"{good} {name}  {', '.join(f.converters)}")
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
@click.option("--strict", is_flag=True, help="Exit with status 5 when a requirement is missing.")
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON on stdout.")
@click.option("--no-color", is_flag=True, help="Print without colour or escapes.")
@click.pass_context
def doctor(ctx: click.Context, *, strict: bool, as_json: bool, no_color: bool) -> None:
    """Check the tools and Python modules the converters need.

    Lists every requirement with its version and the converters that use it. A missing one
    comes with the command that installs it. A missing tool only disables its converters, so
    the exit status is 0 unless --strict is given.
    """
    mode = choose_mode(
        json=as_json, quiet=False, no_color=no_color, isatty=sys.stdout.isatty(), env=os.environ
    )
    findings = _findings()
    if mode is Mode.JSON:
        click.echo(json.dumps(_json(findings)))
    else:
        show(_text(findings, mode), mode)
    if strict and not all(f.found for f in findings):
        ctx.exit(exit_status("missing_tool"))
