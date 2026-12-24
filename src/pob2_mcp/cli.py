"""``pob2-mcp`` command line: run the MCP server or the window, control PoB, inspect build files."""

from __future__ import annotations

import json
import sys

import click

from . import __version__, control
from .core_cli import register as _register_file_commands


def _print(result: dict) -> None:
    click.echo(json.dumps(result, indent=2, ensure_ascii=False, default=str))


@click.group()
@click.version_option(__version__, prog_name="pob2-mcp")
def main() -> None:
    """pob2-mcp: Path of Building (PoE2) as an MCP server."""


@main.command()
@click.option("--transport", type=click.Choice(["stdio", "streamable-http", "sse"]), default="stdio")
@click.option("--port", type=int, default=None, help="HTTP port (default 49572); the server listens on 127.0.0.1 only.")
def serve(transport: str, port: int | None) -> None:
    """Run the MCP server (stdio by default, for Claude and other MCP clients)."""
    from .agents import LINK_PORT
    from .server import run

    run(transport, port=port or LINK_PORT)


@main.command("engine-worker", hidden=True)
@click.argument("folders", nargs=2)
def engine_worker(folders: tuple[str, str]) -> None:
    """One hidden copy of PoB's engine; the optimisers start these themselves."""
    from .engine_worker import main as work

    sys.exit(work(list(folders)))


@main.command()
def app() -> None:
    """Open the pob2-mcp window (status, MCP link, controls)."""
    from .app import run

    run()


@main.command()
def shortcut() -> None:
    """Put a "pob2-mcp" shortcut on the desktop (opens the window, no console)."""
    from .agents import create_desktop_shortcut

    _print(create_desktop_shortcut())


@main.command()
def status() -> None:
    """Are the hooks injected, is PoB running, is the bridge answering?"""
    result = control.status()
    _print(result)
    sys.exit(0 if result["hooks_installed"] else 1)


@main.command()
def inject() -> None:
    """Add or repair the hooks in PoB's Modules/Main.lua."""
    _print(control.inject())


@main.command()
def detach() -> None:
    """Remove the hooks from PoB's Modules/Main.lua."""
    _print(control.detach())


@main.command()
def start() -> None:
    """Start Path of Building."""
    _print(control.start())


@main.command()
@click.option("--force", is_flag=True, help="Kill PoB if it does not close (unsaved work is lost).")
def stop(force: bool) -> None:
    """Close Path of Building."""
    _print(control.stop(force=force))


@main.command()
@click.option("--force", is_flag=True, help="Kill PoB if it does not close (unsaved work is lost).")
def restart(force: bool) -> None:
    """Close and start Path of Building again."""
    _print(control.restart(force=force))


@main.command()
@click.option("--offline", is_flag=True, help="Do not ask GitHub for the latest release.")
def version(offline: bool) -> None:
    """Installed and latest Path of Building version."""
    _print(control.version(check_latest=not offline))


_register_file_commands(main)


if __name__ == "__main__":
    main()
