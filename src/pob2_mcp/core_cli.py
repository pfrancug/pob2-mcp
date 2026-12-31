"""Build-file commands: ``pob2-mcp parse``, ``pob2-mcp validate``, ``pob2-mcp diff``.

Implemented with click so they can be mounted on the package-wide CLI group
(see :mod:`pob2_mcp.cli`).  Each command returns a process exit code:

* ``0`` success / no differences / valid
* ``1`` validation errors or differences found
* ``2`` parse or I/O error
"""

from __future__ import annotations

import json
import sys
from typing import Any, Optional

import click

from . import __version__
from .api import Build
from .diff import diff_files
from .exceptions import PoB2Error
from .validation import validate_file


def summary(build: Build) -> str:
    """Human readable one-screen summary of a build."""
    model = build.model()
    item_count = len(build.items.items())  # the model repeats the shared items in every set
    group_count = sum(len(skill_set.skills) for skill_set in model.skills.skill_sets)
    spec = model.tree.get_active_spec()
    node_count = len(spec.get_allocated_nodes()) if spec else 0
    return "\n".join(
        [
            f"file:       {build.path if build.path else '<memory>'}",
            f"root:       {build.root_tag}",
            f"class:      {model.build.class_name} ({model.build.ascend_class_name})",
            f"level:      {model.build.level}",
            f"target:     {model.build.target_version}",
            f"item sets:  {len(model.items.item_sets)} ({item_count} items)",
            f"skills:     {len(model.skills.skill_sets)} set(s), {group_count} socket group(s)",
            f"tree:       {len(model.tree.specs)} spec(s), {node_count} allocated node(s)",
            f"nodes:      {spec.nodes if spec else ''}",
        ]
    )


@click.command("parse")
@click.argument("file", type=click.Path(exists=True, dir_okay=False))
@click.option("--json", "as_json", is_flag=True, help="Dump the full build model as JSON.")
@click.option("--validate", "do_validate", is_flag=True, help="Validate before printing.")
def parse_cmd(file: str, as_json: bool, do_validate: bool) -> None:
    """Parse FILE and print a summary (or the whole model with --json)."""
    try:
        build = Build.load(file)
    except PoB2Error as exc:
        click.echo(f"error: {exc}", err=True)
        raise click.exceptions.Exit(2) from exc

    if do_validate:
        from .validation import validate_build

        report = validate_build(build)
        if not report.ok:
            click.echo(str(report), err=True)
            raise click.exceptions.Exit(1)

    if as_json:
        payload: Any = build.model().model_dump(by_alias=True, mode="json", exclude_none=True)
        click.echo(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    else:
        click.echo(summary(build))


@click.command("validate")
@click.argument("file", type=click.Path(exists=True, dir_okay=False))
@click.option("--json", "as_json", is_flag=True, help="Emit the report as JSON.")
@click.option("--strict", is_flag=True, help="Treat warnings as errors.")
def validate_cmd(file: str, as_json: bool, strict: bool) -> None:
    """Validate FILE and report structural/semantic problems."""
    report = validate_file(file)
    if as_json:
        click.echo(json.dumps(report.to_dict(), indent=2))
    else:
        click.echo(f"{'valid' if report.ok else 'invalid'}: {file}")
        click.echo(str(report))
    if not report.ok or (strict and report.warnings):
        raise click.exceptions.Exit(1)


@click.command("diff")
@click.argument("left", type=click.Path(exists=True, dir_okay=False))
@click.argument("right", type=click.Path(exists=True, dir_okay=False))
@click.option("--json", "as_json", is_flag=True, help="Emit changes as JSON.")
@click.option("--quiet", "-q", is_flag=True, help="Only set the exit code.")
def diff_cmd(left: str, right: str, as_json: bool, quiet: bool) -> None:
    """Show semantic differences between LEFT and RIGHT."""
    try:
        changes = diff_files(left, right)
    except PoB2Error as exc:
        click.echo(f"error: {exc}", err=True)
        raise click.exceptions.Exit(2) from exc

    if as_json:
        click.echo(json.dumps(changes.to_dict(), indent=2))
    elif not quiet:
        if changes:
            click.echo(str(changes))
            click.echo(changes.summary())
        else:
            click.echo("builds are equivalent")
    if changes:
        raise click.exceptions.Exit(1)


CORE_COMMANDS = (parse_cmd, validate_cmd, diff_cmd)


def register(group: click.Group) -> click.Group:
    """Mount the core commands on an existing click group."""
    for command in CORE_COMMANDS:
        group.add_command(command)
    return group


__all__ = ["CORE_COMMANDS", "register", "summary", "parse_cmd", "validate_cmd", "diff_cmd", "__version__"]
