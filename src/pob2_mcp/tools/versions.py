"""What a Path of Building update changed, and which builds it affects (compare group)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import control, pob_versions
from ..live import BridgeCommandError
from ..pob_calc import PoBCalcError
from . import common, party as party_tools
from .common import mcp

#: a call stops measuring builds after this many seconds; calling again goes on
BUDGET = 45.0


def _measure(xml: str, bridge: Any) -> Dict[str, Any]:
    result = common.calculate(xml, bridge=bridge)
    skills = []
    for entry in common._skills(result):
        stats = dict(entry.get("stats") or {})
        stats.update({f"Minion.{k}": v for k, v in (entry.get("minion") or {}).get("stats", {}).items()})
        skills.append({"group": entry["group"], "skill": entry["skill"], "stats": stats})
    return {"sha256": pob_versions.digest(xml), "xml": xml, "stats": common._pick(result.output, None),
            "skills": skills}


def _library(folder: str, paths: Optional[List[str]] = None) -> Dict[str, Path]:
    """Saved builds by their path in PoB's build folder: those named, or all in `folder`."""
    if paths:
        root = Path(common._request("lib_list", recursive=False)["root"])
        out = {}
        for path in paths:
            rel = path.replace("\\", "/").lstrip("/")
            if ".." in rel:
                raise ValueError("path must stay inside PoB's build folder")
            rel += "" if rel.lower().endswith(".xml") else ".xml"
            if not (root / rel).is_file():
                raise ValueError(f"no saved build {rel}")
            out[rel] = root / rel
        return out
    reply = common._request("lib_list", folder=folder, recursive=True)
    entries = reply.get("entries") or []
    return {e["path"]: Path(reply["root"]) / e["path"] for e in entries if e.get("kind") == "build"}


@mcp.tool()
def remember_builds(folder: str = "", paths: Optional[List[str]] = None) -> Dict[str, Any]:
    """Store PoB's numbers for saved builds, so compare_pob_versions can show what the next
    PoB update changed in them. Call it before updating PoB.

    folder: only this folder of PoB's build folder (default: all builds); paths: only these builds.
    A build already stored with this PoB version and not changed since is skipped. The build
    files are only read. A hidden PoB calculates, about a second per build; after 45 seconds the
    call ends and `remaining` says how many are left: call it again to go on.
    """
    def run() -> Dict[str, Any]:
        version = pob_versions.keep()
        if version is None:
            raise ValueError("the installed Path of Building version is unknown")
        stored = pob_versions.load_builds(version)
        unchanged, todo = 0, {}
        for name, path in _library(folder, paths).items():
            xml = path.read_text(encoding="utf-8")
            if stored.get(name, {}).get("sha256") == pob_versions.digest(xml):
                unchanged += 1
            else:
                todo[name] = xml

        def measure() -> Dict[str, Any]:
            records, failed, left = {}, {}, 0
            deadline = time.monotonic() + BUDGET
            with common.Bridge(timeout=60.0) as bridge:
                for name, xml in todo.items():
                    if time.monotonic() > deadline:
                        left += 1
                        continue
                    try:
                        records[name] = _measure(xml, bridge)
                    except PoBCalcError as exc:
                        failed[name] = str(exc)
            return {"records": records, "failed": failed, "left": left}

        found = party_tools.in_hidden(measure, next(iter(todo))) if todo else measure()
        for name, record in found["records"].items():
            pob_versions.store_build(version, name, record)
        out: Dict[str, Any] = {"pob_version": version, "stored": list(found["records"]), "already_stored": unchanged}
        if found["failed"]:
            out["failed"] = found["failed"]
        if found["left"]:
            out["remaining"] = found["left"]
        if found.get("slower_because"):
            out["slower_because"] = found["slower_because"]
        return out
    return common._safe(run)


def _changes(old: pob_versions.Source, new: pob_versions.Source, tree: Optional[str]) -> Dict[str, Any]:
    try:
        reply = common._request("ver_diff", timeout=120, old=f"{old.root.as_posix()}/", new=f"{new.root.as_posix()}/",
                                files={"old": old.files(tree), "new": new.files(tree)}, tree=tree)
    except BridgeCommandError as exc:
        if "unknown cmd" in str(exc):
            raise RuntimeError("PoB runs an older bridge without this command; call pob_restart first") from exc
        raise
    # an empty Lua table arrives as a list
    kinds = {name: {key: found.get(key) or [] for key in ("added", "removed", "changed")}
             for name, found in (reply.get("kinds") or {}).items()} if reply.get("kinds") else {}
    if not kinds:
        raise RuntimeError("Path of Building could not read the data files of these versions")
    unreadable = {side: files for side, files in (reply.get("unreadable") or {}).items() if files}
    return {"kinds": kinds, "unreadable": unreadable}


def _size(entry: Dict[str, Any]) -> float:
    rows = list(entry.get("stats", {}).values()) + [r for s in entry.get("skills", []) for r in s["stats"].values()]
    return max((abs(r.get("change_percent", 100.0)) for r in rows), default=0.0)


def _affected(old: pob_versions.Source, new: pob_versions.Source, kinds: Dict[str, Any], tree: Optional[str],
              folder: str, limit: int, offset: int, fresh: Dict[str, Any]) -> Dict[str, Any]:
    """Each saved build: PoB's numbers in both versions, and what it uses that changed. What
    PoB calculates now is put in `fresh`, for the caller to store."""
    before, after = pob_versions.load_builds(old.version), pob_versions.load_builds(new.version)
    wanted = folder.replace("\\", "/").strip("/")
    saved = _library(wanted)
    names = list(saved) + [n for n in before if n not in saved and (not wanted or n.startswith(wanted + "/"))]
    moved: List[Dict[str, Any]] = []
    uses_only: List[Dict[str, Any]] = []
    same, unaffected, unread, failed, left = [], [], {}, {}, 0
    deadline = time.monotonic() + BUDGET
    with common.Bridge(timeout=60.0) as bridge:
        for name in names:
            record = before.get(name)
            try:
                xml = record["xml"] if record else saved[name].read_text(encoding="utf-8")
                used = pob_versions.uses(xml, kinds, tree)
            except Exception as exc:  # noqa: BLE001 - one odd file must not hide the others
                unread[name] = str(exc)
                continue
            entry: Dict[str, Any] = {"build": name}
            minor = sum("minor" in u for u in used)
            about = {"uses": used[:limit], "uses_changed": len(used) - minor,
                     **({"minor_changes": minor} if minor else {})}
            if record:
                now = after.get(name)
                if not now or now["sha256"] != record["sha256"]:
                    now = None
                    if new.installed and time.monotonic() < deadline:
                        try:
                            now = _measure(xml, bridge)
                            fresh[name] = now
                        except PoBCalcError as exc:
                            failed[name] = str(exc)
                    elif new.installed:
                        left += 1
                if now:
                    changes = pob_versions.number_changes(record, now)
                    if changes:
                        moved.append({**entry, **changes, **about})
                    else:
                        same.append(name)
                    continue
            if used:
                uses_only.append({**entry, **about})
            else:
                unaffected.append(name)
    moved.sort(key=_size, reverse=True)
    uses_only.sort(key=lambda e: (-e["uses_changed"], -e.get("minor_changes", 0)))
    out: Dict[str, Any] = {"numbers_changed": len(moved), "numbers_same": len(same),
                           "not_measured": len(uses_only) + len(unaffected),
                           "not_measured_and_use_a_change": len(uses_only),
                           "changed": moved[offset:offset + limit], "same": same[:50],
                           "uses_something_changed": uses_only[offset:offset + limit],
                           "uses_nothing_changed": unaffected[:50]}
    if failed:
        out["pob_could_not_calculate"] = failed
    if unread:
        out["could_not_read"] = unread
    if left:
        out["remaining"] = left
        out["remaining_note"] = "call again to have PoB calculate the rest"
    if uses_only or unaffected:
        out["note"] = (f"there are no stored numbers from {old.version} for the builds under uses_something_changed "
                       "and uses_nothing_changed, so whether their numbers moved is unknown; call remember_builds "
                       "before the next update")
    return {k: v for k, v in out.items() if v != [] and v != {}}


@mcp.tool()
def compare_pob_versions(old: str = "", new: str = "", builds: str = "", check_builds: bool = True, kind: str = "",
                         search: str = "", limit: int = 10, offset: int = 0, changelog: bool = True) -> Dict[str, Any]:
    """What changed between two Path of Building versions, and which saved builds it affects.

    old, new: a version pob2-mcp has kept ("0.27.0"), or a folder with another PoB. Default:
    the last version before the installed one, against the installed one.
    Answer: PoB's release notes (`changelog`), `data` per kind (gems, spectres, other_skills,
    bases, uniques, runes, mods, passives) with what is new, gone and changed, changes that
    touch many gems at once (`shared_changes`), and `builds`: for builds stored by
    remember_builds PoB's numbers in both versions; for the others only what they use that changed.
    builds: only this folder of PoB's build folder; check_builds=false skips the builds.
    kind, search: only this kind, or records with this text; limit and offset page the lists.
    Nothing is changed. A hidden PoB does the work: a few seconds, plus about one per stored
    build the first time.
    """
    def run() -> Dict[str, Any]:
        if kind and kind not in KINDS:
            raise ValueError(f"kind must be one of {', '.join(KINDS)}")
        if limit < 1 or offset < 0:
            raise ValueError("limit must be at least 1 and offset at least 0")
        installed = pob_versions.keep() or control.installed_version()["version"] or ""
        target = new or "installed"
        first = old
        if not first:
            is_folder = "/" in target or "\\" in target
            first = pob_versions.previous(installed if target == "installed" or is_folder else target) or ""
            if not first:
                raise ValueError(
                    f"no older Path of Building version is kept yet: {installed} is the first one. After the next "
                    "update this shows what changed. To compare now, pass old as a folder with an older version")

        def compare() -> Dict[str, Any]:
            fresh: Dict[str, Any] = {}
            with pob_versions.source(first) as a, pob_versions.source(target) as b:
                tree = pob_versions.common_tree(a, b)
                found = _changes(a, b, tree)
                kinds = found["kinds"]
                out: Dict[str, Any] = {"old": a.version, "new": b.version, "kept_versions": pob_versions.kept()}
                if changelog and not (kind or search):
                    notes = pob_versions.changelog_between(b.changelog, a.version, b.version) \
                        if a.version[:1].isdigit() and b.version[:1].isdigit() else []
                    if notes:
                        out["changelog"] = notes
                out["data"] = pob_versions.summarise(kinds, kind=kind, search=search, limit=limit, offset=offset)
                shared = list(pob_versions.shared_changes(kinds).values())
                if shared and not (search or (kind and kind != "gems")):
                    out["shared_changes"] = shared[:20]
                if not (kind or search):
                    files = pob_versions.changed_files(a, b)
                    if files["calculation"]:
                        out["calculation_code_changed"] = files["calculation"]
                    if files["other_data"]:
                        out["other_data_files_changed"] = files["other_data"]
                if b.trees and tree != b.trees[-1]:
                    out["passive_tree"] = (f"{b.version} has a new passive tree ({b.trees[-1]}); the passives are compared "
                                           f"for tree {tree}, which both versions have" if tree else
                                           "the two versions have no passive tree in common, so passives are not compared")
                if found["unreadable"]:
                    out["could_not_compare"] = found["unreadable"]
                if check_builds:
                    out["builds"] = _affected(a, b, kinds, tree, builds, limit, offset, fresh)
            return {"answer": out, "version": b.version, "records": fresh}

        saved = next(iter(_library("")), "")
        found = party_tools.in_hidden(compare, saved)
        for name, record in found["records"].items():
            pob_versions.store_build(found["version"], name, record)
        if found.get("slower_because"):
            found["answer"]["slower_because"] = found["slower_because"]
        return found["answer"]
    return common._safe(run)


KINDS = ("gems", "spectres", "other_skills", "bases", "uniques", "runes", "mods", "passives")
