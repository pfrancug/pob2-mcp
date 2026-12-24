"""Setup tools: status, hooks, PoB start and stop, and the build library."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from .. import background, control
from ..live import LiveError, backup_build_file
from . import common
from .common import mcp


@mcp.tool()
def pob_status() -> Dict[str, Any]:
    """Is PoB running, are our hooks injected, is the bridge answering and switched on?
    `hidden_pob`: the hidden PoB of this server (running, the build it holds, memory)."""
    def run() -> Dict[str, Any]:
        repaired = control.auto_reinject()
        result = control.status()
        if repaired:
            result["auto_reinjected"] = repaired["message"]
        result["hidden_pob"] = background.status()  # asks only one that runs; never starts it
        if result["bridge_listening"]:
            try:
                ping = common._request("ping", timeout=5)
                result["bridge"] = {k: ping.get(k) for k in ("bridge", "enabled", "clients", "last_cmd",
                                                              "last_cmd_at", "app", "lookups")}
                on_disk = control.bridge_file_version()
                if on_disk and ping.get("bridge") != on_disk:
                    result["reason"] = (f"PoB runs bridge {ping.get('bridge')} but {on_disk} is installed; "
                                        "restart PoB (pob_restart) to load it")
                info = common._request("info", timeout=5)
                result["open_build"] = {k: info[k] for k in ("open", "reason", "name", "file", "dirty", "hidden_copy",
                                                             "warning") if info.get(k) is not None}
            except LiveError as exc:
                result["bridge"] = {"error": str(exc)}
        return result
    return common._safe(run)


def _backup_library_file(path: str) -> Optional[str]:
    """Copy a build from PoB's build folder aside before it is deleted or overwritten."""
    try:
        source = Path(common._request("lib_list", recursive=False)["root"]) / (
            path if path.lower().endswith(".xml") else path + ".xml")
    except (KeyError, LiveError):
        return None
    if not source.is_file():
        return None
    return str(backup_build_file(source))


@mcp.tool()
def pob_inject() -> Dict[str, Any]:
    """Add or repair the pob2-mcp hooks in PoB's Modules/Main.lua. Takes effect after a PoB restart."""
    return common._safe(_without_hidden, control.inject)


@mcp.tool()
def pob_detach() -> Dict[str, Any]:
    """Remove the pob2-mcp hooks from PoB's Modules/Main.lua. Takes effect after a PoB restart."""
    return common._safe(control.detach)


@mcp.tool()
def pob_start() -> Dict[str, Any]:
    """Start Path of Building if it is not running, and wait for the bridge."""
    return common._safe(control.start)


def _without_hidden(action: Any, **kwargs: Any) -> Any:
    """End the hidden PoB first: it keeps PoB's DLL open, which could get in the way of a PoB update."""
    background.close()
    return action(**kwargs)


@mcp.tool()
def pob_stop(force: bool = False) -> Dict[str, Any]:
    """Close Path of Building. PoB asks about unsaved work; force=true kills it (unsaved work is lost)."""
    return common._safe(_without_hidden, control.stop, force=force)


@mcp.tool()
def pob_restart(force: bool = False) -> Dict[str, Any]:
    """Close and start Path of Building again (needed after pob_inject / pob_detach)."""
    return common._safe(_without_hidden, control.restart, force=force)


@mcp.tool()
def pob_version(check_latest: bool = True) -> Dict[str, Any]:
    """Installed PoB version, the version the hooks were applied to, and the latest release on GitHub."""
    return common._safe(control.version, check_latest=check_latest)


@mcp.tool()
def bridge_switch(on: bool) -> Dict[str, Any]:
    """Switch the bridge on or off. Off: PoB stays open but refuses every build command."""
    return common._safe(common._request, "enable" if on else "disable")


@mcp.tool()
def list_builds(folder: str = "", recursive: bool = True) -> Dict[str, Any]:
    """Builds and folders in PoB's build folder (paths are relative to it). `open` is the file of the
    build open in PoB; its entry has `open`: true."""
    def run() -> Dict[str, Any]:
        reply = common._request("lib_list", folder=folder, recursive=recursive)
        root = str(reply.get("root") or "")
        opened = str(reply.get("open") or "").replace("\\", "/").lower()
        for entry in reply.get("entries", []):
            if opened and entry.get("kind") == "build" and (root + entry["path"]).replace("\\", "/").lower() == opened:
                entry["open"] = True
            stamp = entry.pop("modified", None)  # Windows FILETIME (100 ns since 1601)
            if isinstance(stamp, (int, float)) and stamp > 0:
                entry["modified"] = datetime.fromtimestamp(stamp / 1e7 - 11644473600).isoformat(timespec="seconds")
        return reply
    return common._safe(run)


@mcp.tool()
def open_build(path: str, discard_unsaved: bool = False) -> Dict[str, Any]:
    """Open a saved build in PoB, e.g. path="guides/Ice Shot", and wait until it is open.
    Returns its name, file, level and class; an error means it did not open, so do not go on
    editing. Refuses if the open build has unsaved changes."""
    return common._safe(common._request, "lib_open", timeout=60, path=path, discard=discard_unsaved)


@mcp.tool()
def new_build(name: str = "Unnamed build", xml: str = "", discard_unsaved: bool = False) -> Dict[str, Any]:
    """Open a new build in PoB: empty, or from build XML, and wait until it is open. Not saved until save_build_as."""
    return common._safe(common._request, "lib_new", timeout=60, name=name, xml=xml or None, discard=discard_unsaved)


@mcp.tool()
def save_build_as(path: str, overwrite: bool = False, expected_build: str = "") -> Dict[str, Any]:
    """Save the open build under a new path in PoB's build folder, e.g. "my builds/Ice Shot v2".
    With overwrite=true an existing file is copied to the backups first.
    expected_build: name or path of the build that must be open; refuses if another one is."""
    def run() -> Dict[str, Any]:
        common._guard()
        backup = _backup_library_file(path) if overwrite else None
        result = common._request("lib_save_as", path=path, overwrite=overwrite,
                                 **common._expect(expected_build))
        return {**result, "backup": backup} if backup else result
    return common._safe(run)


@mcp.tool()
def move_build(path: str, to: str) -> Dict[str, Any]:
    """Rename or move a saved build inside PoB's build folder."""
    def run() -> Dict[str, Any]:
        common._guard()
        return common._request("lib_move", path=path, to=to)
    return common._safe(run)


@mcp.tool()
def delete_build(path: str, confirm: bool = False) -> Dict[str, Any]:
    """Delete a saved build file; a copy goes to the backups. Ask the user, then pass confirm=true."""
    if not confirm:
        return {"error": "not deleted: ask the user, then pass confirm=true (a backup copy is kept)"}

    def run() -> Dict[str, Any]:
        common._guard()
        backup = _backup_library_file(path)
        return {**common._request("lib_delete", path=path), "backup": backup}
    return common._safe(run)


@mcp.tool()
def create_folder(path: str) -> Dict[str, Any]:
    """Create a folder in PoB's build folder."""
    return common._safe(common._request, "lib_new_folder", path=path)


@mcp.tool()
def delete_folder(path: str, confirm: bool = False) -> Dict[str, Any]:
    """Delete an empty folder in PoB's build folder. Ask the user, then pass confirm=true."""
    if not confirm:
        return {"error": "not deleted: ask the user, then pass confirm=true"}
    return common._safe(common._request, "lib_delete_folder", path=path)
