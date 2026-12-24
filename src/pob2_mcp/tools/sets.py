"""Set tools: create, copy, rename and delete trees and sets, notes, class and ascendancy,
and measure whole sets side by side without switching the open build."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import undo
from ..api import Build
from ..live import LiveSession
from . import build as build_tools, changes as changes_tools, common
from .common import mcp

#: what each kind of set is called in messages
KINDS = {"tree": "passive tree", "items": "item set", "skills": "skill set", "config": "config set"}


def _pick_set(entries: List[Dict[str, Any]], which: Any, kind: str) -> Dict[str, Any]:
    """One entry of a list_sets list, by id or name (exact, then any case, then a unique part)."""
    text = str(which).strip()
    if text.isdigit():
        for entry in entries:
            if entry["id"] == int(text):
                return entry
    for same in (lambda name: name == text, lambda name: name.lower() == text.lower(),
                 lambda name: text.lower() in name.lower()):
        found = [entry for entry in entries if same(entry["name"])]
        if len(found) == 1:
            return found[0]
        if found:
            raise ValueError(f"more than one {KINDS[kind]} matches {text!r}; use its id")
    names = ", ".join(f"{entry['id']} {entry['name']}" for entry in entries)
    raise ValueError(f"no {KINDS[kind]} matches {text!r}; the build has: {names}")


def _edit(expected_build: str, change: Dict[str, Any],
          run: Callable[[LiveSession], Tuple[Dict[str, Any], Callable[[], Dict[str, Any]]]],
          build: str = "") -> Dict[str, Any]:
    """Run a change on the open build, with an undo step. `run` makes the change and returns
    its answer and a function for the part read afterwards: the undo step is kept in between,
    so a calculation that fails cannot leave a changed build without one. With `build`, a saved
    one, the hidden PoB makes the change and that file is written."""
    saved = build_tools._saved(build)
    if saved is not None:
        return changes_tools.edit_saved(saved, [change], lambda session, _document: (None, *run(session)),
                                        expected_build)
    common._guard()
    with LiveSession(expect=expected_build) as session:
        info = session.info()
        if info.raw.get("hidden_copy"):
            raise ValueError(f"{info.raw.get('warning')}. Nothing was changed")
        original = session.read_xml()
        try:
            answer, finish = run(session)
        except Exception as exc:
            if not _changed(session, original):
                raise
            undo.push(original, file=info.file, name=info.name, changes=[change])
            raise RuntimeError(f"{exc}. The build was changed before this failed; undo_edit restores it") from exc
        undo.push(original, file=info.file, name=info.name, changes=[change])
        answer.update(common._after(finish))
    answer["build"] = info.name
    answer["undo"] = "undo_edit restores the build as it was"
    return answer


def _changed(session: LiveSession, original: str) -> bool:
    try:
        return session.read_xml() != original
    except Exception:  # noqa: BLE001 - PoB cannot be read, so nothing is known to have changed
        return False


@mcp.tool()
def manage_set(kind: str, action: str, which: str = "", name: str = "", activate: bool = False,
               expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """Create, copy, rename or delete a passive tree, item set, skill set or config set of
    the open build, as PoB's own set lists do.

    kind: "tree", "items", "skills" or "config". action: "create" (empty; a new tree keeps
    the class and ascendancy), "copy", "rename" or "delete".
    which: the set to copy, rename or delete (name or id from list_sets).
    name: the new name (create, copy, rename). activate=true also switches to the new or
    copied set, to edit it. Switching to an empty tree or item set makes PoB take off what no
    longer fits (a charm, an off-hand, supports of item skills), as its dropdowns do; deleting
    the active set switches to the one before it. A build keeps at least one of each.
    Returns list_sets' lists and PoB's headline numbers. Not written to disk (save_build);
    undo_edit reverts it. expected_build: name or path of the build that must be open.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    Its file is written at once, with a backup and an undo step; refused while it is open in PoB.
    """
    def run() -> Dict[str, Any]:
        if kind not in KINDS:
            raise ValueError("kind must be tree, items, skills or config")
        if action not in ("create", "copy", "rename", "delete"):
            raise ValueError("action must be create, copy, rename or delete")
        if action != "create" and not which:
            raise ValueError(f"say which {KINDS[kind]} to {action}")
        if action != "delete" and not name.strip():
            raise ValueError("give a name for the set")

        def change(session: LiveSession) -> Tuple[Dict[str, Any], Callable[[], Dict[str, Any]]]:
            params: Dict[str, Any] = {"kind": kind, "action": action}
            if action != "create":
                entry = _pick_set(common._request("set_list")[kind], which, kind)
                params["set"] = entry["id"]  # "id" numbers the bridge request itself
            if action != "delete":
                params.update(name=name.strip(), activate=activate)
            made = common._request("set_manage", **params, **common._expect(expected_build))
            return ({"done": f"{action} {KINDS[kind]}", **made},
                    lambda: {"sets": common._request("set_list"), "stats": common._calc(session.read_xml())["stats"]})

        return _edit(expected_build, {"manage_set": kind, "action": action, "which": which, "name": name}, change,
                     build)
    return common._safe(run)


@mcp.tool()
def change_class(class_name: str = "", ascendancy: str = "", reset_tree: bool = False,
                 connect: bool = False, expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """Change the class and/or ascendancy of the open build's active tree, as PoB's
    dropdowns do. An ascendancy alone also picks its class; ascendancy "None" removes it.

    Passives of the old ascendancy are removed. When a class change would reset the tree,
    nothing is changed unless reset_tree=true (drop the passives that lose their
    connection) or connect=true (PoB's "Connect Path": allocate the way to the new class's
    start first). Returns class and points before and after, and PoB's numbers before and
    after. undo_edit reverts it. expected_build: name or path of the build that must be open.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    Its file is written at once, with a backup and an undo step; refused while it is open in PoB.
    """
    def run() -> Dict[str, Any]:
        if not class_name and not ascendancy:
            raise ValueError("give a class or an ascendancy")

        def change(session: LiveSession) -> Tuple[Dict[str, Any], Callable[[], Dict[str, Any]]]:
            before = common._calc(session.read_xml())["stats"]
            changed = common._request("set_class", **{"class": class_name}, ascendancy=ascendancy,
                                      reset=reset_tree, connect=connect, **common._expect(expected_build))
            return ({"tree": {"before": changed["before"], "after": changed["after"]}},
                    lambda: {"stats": common._delta(before, common._calc(session.read_xml())["stats"])})

        return _edit(expected_build, {"change_class": class_name, "ascendancy": ascendancy}, change, build)
    return common._safe(run)


def _notes(build: Build) -> str:
    return "".join(build.notes.element.itertext()).strip()


@mcp.tool()
def get_notes(build: str = "") -> Dict[str, Any]:
    """A build's notes (PoB's Notes tab). Colour codes such as ^7 or ^xAABBCC are PoB's.

    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    return common._safe(lambda: {"notes": _notes(Build.loads(common._open_xml()))}, build=build_tools._saved(build))


def _write_notes(build: Build, text: str, append: bool) -> None:
    old = _notes(build)
    new = text.replace("\r\n", "\n")
    if append and old:
        new = f"{old}\n{new}"
    # written as it is: the handle's own setter indents each line, and PoB would
    # keep that indentation as part of the notes
    build.notes.element.text = new
    build._touch()


@mcp.tool()
def set_notes(text: str, append: bool = False, expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """Replace the open build's notes, or with append=true add to the end of them. Not
    written to disk (save_build); undo_edit reverts it.
    expected_build: name or path of the build that must be open.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    Its file is written at once, with a backup and an undo step; refused while it is open in PoB.
    """
    what = {"set_notes": "append" if append else "replace"}
    saved = build_tools._saved(build)

    def change(session: LiveSession) -> Tuple[Dict[str, Any], Callable[[], Dict[str, Any]]]:
        edited = Build.loads(session.read_xml())
        _write_notes(edited, text, append)
        session.push(edited, save=False)
        return {}, lambda: {"notes": _notes(Build.loads(session.read_xml()))}

    def change_saved(session: LiveSession, document: str) -> Any:
        edited = Build.loads(document)
        _write_notes(edited, text, append)
        return edited, {}, lambda: {"notes": _notes(Build.loads(session.read_xml()))}

    if saved is not None:
        return common._safe(lambda: changes_tools.edit_saved(saved, [what], change_saved, expected_build))
    return common._safe(lambda: _edit(expected_build, what, change))


def _resolve(option: Dict[str, Any], lists: Dict[str, Any]) -> Dict[str, int]:
    """The set ids an option of compare_sets asks for."""
    unknown = sorted(set(option) - set(KINDS) - {"name", "loadout", "main_group"})
    if unknown:
        raise ValueError(f"unknown key {', '.join(unknown)}; give tree, items, skills, config, "
                         "loadout, main_group or name")
    chosen: Dict[str, int] = {}
    if option.get("loadout"):
        found = common._request("set_loadout", name=str(option["loadout"]))
        chosen.update({kind: int(found[kind]) for kind in KINDS if found.get(kind) is not None})
    for kind in KINDS:
        if option.get(kind) not in (None, ""):
            chosen[kind] = _pick_set(lists[kind], option[kind], kind)["id"]
    if not chosen and not option.get("main_group"):
        raise ValueError("each option needs a tree, items, skills, config, loadout or main_group")
    return chosen


@mcp.tool()
def compare_sets(options: List[Dict[str, Any]], fields: Optional[List[str]] = None,
                 expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """PoB's numbers for other combinations of a build's sets, side by side, without
    switching the build (e.g. a planted and an unplanted config set, or two gear sets).

    options: [{"name": "boss", "config": "Boss"}, {"items": "Endgame", "tree": 2}, ...], each
    with any of tree, items, skills, config (name or id from list_sets), loadout (a PoB
    loadout; sets given beside it win) and main_group (the skill group shown as main).
    What an option leaves out stays as the build has it now. PoB switches and calculates a
    hidden copy per option, so the numbers are what switch_set would give. Returns the current numbers and, per option, the sets used and before,
    after and difference per stat.

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        if not options:
            raise ValueError("give at least one option")
        xml = common._open_xml()
        lists = common._request("set_list")
        variants = []
        for number, option in enumerate(options, 1):
            chosen = _resolve(option, lists)
            variant = common._request("set_variant", xml=xml, **chosen)["xml"] if chosen else xml
            if option.get("main_group"):
                build = Build.loads(variant)
                build.meta.set("mainSocketGroup", int(option["main_group"]))
                variant = build.to_xml()
            used = {kind: next(e["name"] for e in lists[kind] if e["id"] == set_id)
                    for kind, set_id in chosen.items()}
            name = option.get("name") or ", ".join(f"{kind}: {label}" for kind, label in used.items()) \
                or f"option {number}"
            variants.append((name, used, variant))
        current = common._calc(xml, fields)["stats"]
        rows = []
        for name, used, variant in variants:
            result = common._calc(variant, fields)
            rows.append({"option": name, "sets": used, "main_skill_group": result.get("main_skill_group"),
                         "stats": common._delta(current, result["stats"], fields)})
        active = {kind: next((e["name"] for e in lists[kind] if e.get("active")), None) for kind in KINDS}
        return {"source": "Path of Building", "current_sets": active, "current": current, "options": rows}
    return common._safe(run, expected_build=expected_build, build=build)
