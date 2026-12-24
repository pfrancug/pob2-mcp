"""In-game build planner files (.build): PoB writes and reads them itself (lua/planner.lua)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from .. import background, control, undo
from ..live import BridgeCommandError, LiveSession
from . import build as build_tools, common
from .common import mcp


@mcp.tool()
def list_planner_files(folder: str = "") -> Dict[str, Any]:
    """The .build files of Path of Exile 2's in-game build planner (name and full path).
    folder: another folder than the game's BuildPlanner folder."""
    return common._safe(lambda: common._request("planner_list", folder=folder))


@mcp.tool()
def export_planner(name: str = "", tree: str = "", skills: str = "", items: str = "",
                   all_loadouts: bool = False, author: str = "", description: str = "",
                   item_text: bool = True, overwrite: bool = False, folder: str = "",
                   expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """Save the open build as a .build file the in-game build planner loads. PoB writes it.

    One file holds one passive tree, skill set and item set: the active ones, or the ones
    you name (name or id, see list_sets). all_loadouts=true writes one file per loadout.
    name: the build name in game and the file name (default: the build's name).
    item_text: items without a note get one listing their mods.
    The format has no place for jewels in tree sockets, pick-one quest choices, or gem level
    and quality (only as note text); `not_in_file` names what a file leaves out. Tell the user.
    overwrite: replace a file that is already there; ask the user first.
    The files go to the game's BuildPlanner folder, or to `folder`. The build is not changed.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        common._guard()
        # the hidden PoB writes no files: it hands back what PoB would write, for _write below
        collect = {"collect": True} if background.current() is not None else {}
        return common._request("planner_export", timeout=60, name=name, tree=tree, skills=skills, items=items,
                               all_loadouts=all_loadouts, author=author, description=description,
                               item_text=item_text, overwrite=overwrite, folder=folder, **collect,
                               **common._expect(expected_build))
    saved = build.strip() if build.strip() not in ("", "open") else None
    answer = common._safe(run, expected_build=expected_build, build=saved)
    # written here, not in run: a body may run a second time and must leave nothing behind
    return common._safe(_write, answer, overwrite, all_loadouts)


def _write(answer: Dict[str, Any], overwrite: bool, all_loadouts: bool) -> Dict[str, Any]:
    """Write the files the hidden PoB made, by PoB's own rules: it makes only the last folder of a
    path, and a file that cannot be opened is an error of its own, not the end of the others."""
    files = answer.get("files") or []
    if not any("bytes" in entry for entry in files):
        return answer  # PoB on screen wrote them itself, or there is only an error
    # a relative `folder` is relative to PoB's own folder
    paths = [Path(entry["path"]) if Path(entry["path"]).is_absolute() else control.pob_dir() / entry["path"]
             for entry in files]
    there = [entry["path"] for entry, path in zip(files, paths) if path.exists()]
    if there and not overwrite:
        return {"error": "already there, nothing was written (overwrite=true replaces): " + ", ".join(there)}
    written, errors = [], list(answer.get("errors") or [])
    for entry, path in zip(files, paths):
        data = bytes.fromhex(entry.pop("bytes", ""))
        try:
            path.parent.mkdir(exist_ok=True)
        except OSError:
            pass
        try:
            path.write_bytes(data)
        except OSError:
            errors.append((f"{path.name}: " if all_loadouts else "") + "Couldn't open the file for writing.")
            continue
        written.append(entry)
    if not written:
        return {"error": "PoB could not write the file: " + "; ".join(errors)}
    answer["files"] = written
    if errors:
        answer["errors"] = errors
    return answer


@mcp.tool()
def import_planner(file: str, tree: bool = True, skills: bool = False, folder: str = "",
                   expected_build: str = "") -> Dict[str, Any]:
    """Bring a .build file of the in-game build planner into the open build, with PoB's import.

    file: a name from list_planner_files, or a full path. tree=true adds its passive tree as
    a new tree and makes it active; skills=true adds its skills as a new skill set and makes
    it active. PoB takes nothing else from these files (no items). `warnings` is what PoB
    skipped. The new tree has no jewels in its sockets and no pick-one quest choices (`lost`
    names those the tree before had), and gems come at PoB's default level and quality, so
    numbers can differ from the build the file was made from. Tell the user. Nothing is written to disk until save_build; undo_edit takes the import back.
    expected_build: name or path of the build that must be open; refuses if another one is.
    """
    def run() -> Dict[str, Any]:
        common._guard()
        with LiveSession(expect=expected_build) as session:
            original = session.read_xml()
            info = session.info()
            before = common._calc(original)["stats"]
            params = dict(file=file, tree=tree, skills=skills, folder=folder,
                          **common._expect(expected_build))
            if session.bridge.open_id is not None:
                params["open_id"] = session.bridge.open_id
            try:
                answer = session.bridge.request("planner_import", **params)
            except BridgeCommandError:
                if session.read_xml() != original:  # PoB failed half-way
                    build_tools._rollback(session, original, info)
                raise
            step = undo.push(original, file=info.file, name=info.name,
                             changes=[{"type": "planner_import", "file": answer["path"],
                                       "tree": tree, "skills": skills}])
            stats = common._after(lambda: {"stats": common._delta(before, common._calc(session.read_xml())["stats"])})
        out = {k: v for k, v in answer.items() if k not in ("id", "ok")}
        out.update(build=info.name, saved=False,
                   undo=f"undo_edit restores the build as it was (step {step})", **stats)
        return out
    return common._safe(run)
