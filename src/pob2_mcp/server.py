"""The MCP server: Path of Building (PoE2) as tools for an LLM.

Every number a tool returns is Path of Building's own: builds are calculated by the
running PoB through the bridge (``lua/bridge.lua``). When PoB is not reachable a
tool says so; it never estimates.

Run it with ``pob2-mcp serve`` (stdio). Tool groups:

* control  - status, inject/detach the hooks, start/stop/restart PoB, bridge on/off,
             PoB version
* library  - list, open, create, save as, move and delete builds and folders, done
             by PoB itself in its own build folder
* build    - read the open build, its stats, skills and items; edit it (swap an item,
             change gems, level, passives, config); save it
* compare  - what-if: PoB's numbers before and after a set of changes, or for two
             saved builds, without touching the open build
* game data - search gems, uniques, item mods and passives, and passive paths, read
             live from PoB (no game data is stored in this project)
"""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from mcp.server.mcpserver import MCPServer

from . import control, live_edit, live_gems, prompts, undo
from .api import Build
from .build_diff import describe_diff
from .exceptions import PoB2Error
from .itemtext import pob_item_mods, pob_item_title, pob_item_without
from .live import Bridge, BridgeCommandError, LiveError, LiveSession, backup_build_file
from .live_validate import resolve_gem
from .objective import Objective
from .pob_calc import PoBCalcError, PoBUnavailable, calculate
from .pob_whatif import WhatIf

INSTRUCTIONS = """Drive Path of Building (PoE2), the build planner for Path of Exile 2.
All numbers come from Path of Building itself; never estimate one. If a tool says
PoB is not reachable, call pob_status, then pob_inject / pob_start as it advises.
Edits change the build open in PoB but are not written to disk until save_build
or save_build_as. Deleting builds or folders needs confirm=true: ask the user first.
A good order for changing a build: inspect (get_build, get_stats, build_warnings,
audit_config), compare on a hidden copy (compare_options, evaluate_many, rank_*,
solve_for, fix_gaps, optimize_tree, optimize_build), apply the winner (edit_build),
verify (get_stats again), undo_edit if it got worse."""

mcp = MCPServer(name="pob2-mcp", instructions=INSTRUCTIONS)
prompts.register(mcp)

#: the stats get_stats returns unless asked for others (keys of PoB's mainOutput)
HEADLINE = [
    "TotalDPS", "CombinedDPS", "FullDPS", "AverageHit", "Speed", "CritChance",
    "Life", "EnergyShield", "Mana", "Spirit", "TotalEHP", "Armour", "Evasion",
    "FireResist", "ColdResist", "LightningResist", "ChaosResist",
    "BlockChance", "MovementSpeedMod", "Str", "Dex", "Int",
]

SKILL_HEADLINE = ["TotalDPS", "CombinedDPS", "AverageHit", "Speed", "CritChance", "HitChance",
                  "ManaCost", "LifeCost", "Cooldown"]

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _clean(value: Any) -> Any:
    """JSON-safe: non-finite numbers become None (PoB uses inf for 'no limit')."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def _request(command: str, timeout: float = 20.0, **params: Any) -> Dict[str, Any]:
    with Bridge(timeout=timeout) as bridge:
        reply = bridge.request(command, timeout=timeout, **params)
    return {k: v for k, v in reply.items() if k not in ("id", "ok")}


def _pick(output: Dict[str, float], fields: Optional[List[str]]) -> Dict[str, Any]:
    if fields == ["*"]:
        return _clean(dict(output))
    keys = fields or HEADLINE
    return _clean({key: output[key] for key in keys if key in output})


def _skills(result: Any, fields: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Per skill group: PoB's own numbers for that group's main skill (damage, speed, ...)."""
    keys = fields if fields and fields != ["*"] else SKILL_HEADLINE
    out: List[Dict[str, Any]] = []
    for group in result.groups:
        entry: Dict[str, Any] = {"group": group.index, "label": group.label, "skill": group.skill,
                                 "enabled": group.enabled, "main": group.index == result.main_group}
        if group.error:
            entry["error"] = group.error
        else:
            entry["stats"] = _pick(group.output, ["*"] if fields == ["*"] else keys)
        out.append(entry)
    return out


def _calc(xml: str, fields: Optional[List[str]] = None, skills: bool = False) -> Dict[str, Any]:
    result = calculate(xml, groups=skills)
    answer = {"stats": _pick(result.output, fields), "level": result.level, "class": result.class_name,
              "ascendancy": result.ascendancy, "main_skill_group": result.main_group}
    if skills:
        answer["skills"] = _skills(result, fields)
    return answer


def _open_xml() -> str:
    with Bridge() as bridge:
        return bridge.read()


def _library_file(path: str) -> str:
    """XML of a saved build, by its path inside PoB's build folder (read-only)."""
    root = _request("lib_list", recursive=False)["root"]
    rel = path.replace("\\", "/").lstrip("/")
    if ".." in rel:
        raise ValueError("path must stay inside PoB's build folder")
    if not rel.lower().endswith(".xml"):
        rel += ".xml"
    return (Path(root) / rel).read_text(encoding="utf-8")


def _item_text(text: str) -> str:
    """Item text as PoB shows it: one stripped line per row (the XML indents them)."""
    return "\n".join(line.strip() for line in str(text).strip().splitlines())


def _apply_changes(build: Build, changes: List[Dict[str, Any]], bridge: Optional[Bridge] = None) -> List[Any]:
    """Apply change dicts to a parsed build (in memory). See edit_build for the shapes."""
    done: List[Any] = []
    for change in changes:
        kind = change.get("type")
        if kind == "item":
            done.append(live_edit.set_item(build, change["slot"], _item_text(change["text"])))
        elif kind == "equip":
            done.append(live_edit.equip_item(build, change["slot"], change["item_id"]))
        elif kind == "remove_item":
            done.append(live_edit.remove_item(build, change["slot"]))
        elif kind == "level":
            done.append(live_edit.set_level(build, int(change["value"])))
        elif kind == "config":
            done.append(live_edit.set_config(build, change["name"], change["value"]))
        elif kind == "deallocate":
            nodes = [int(n) for n in change["nodes"]]
            done.append({kind: [n for n in nodes if build.deallocate(n)]})
        elif kind == "allocate":
            nodes = [int(n) for n in change["nodes"]]
            weapon_set = _weapon_set_number(change.get("weapon_set"))
            if weapon_set:
                if bridge is None:
                    raise ValueError("weapon-set passives need Path of Building running")
                done.append(_allocate_weapon_set(build, nodes, weapon_set, bridge))
            else:
                if bridge is not None:
                    _refuse_weapon_set_only(nodes, _special_passives(bridge))
                done.append({kind: [n for n in nodes if build.allocate(n)]})
        elif kind == "weapon_set":
            if bridge is None:
                raise ValueError("weapon-set passives need Path of Building running")
            target = change.get("weapon_set")
            if target is None:
                raise ValueError('weapon_set needs "weapon_set": 1, 2 or 3 (0 moves passives back to the main tree)')
            done.append(_move_weapon_set(build, [int(n) for n in change["nodes"]], int(target), bridge))
        elif kind == "choose":
            if bridge is None:
                raise ValueError("choosing a passive's option needs Path of Building running")
            done.append({"choose": _choose_options(build, change.get("nodes"), _special_passives(bridge))})
        elif kind == "quest_rewards":
            if bridge is None:
                raise ValueError("quest reward passives need Path of Building running")
            done.append(_take_quest_rewards(build, _special_passives(bridge)))
        elif kind == "attributes":
            choices = change.get("nodes")
            if not isinstance(choices, dict) or not choices:
                raise ValueError('attributes needs nodes: {"node id": "Strength"|"Dexterity"|"Intelligence"}')
            chosen = {}
            for node, attr in choices.items():
                name = _ATTRIBUTES.get(str(attr).strip().lower())
                if not name:
                    raise ValueError(f"attribute for node {node} must be Strength, Dexterity or Intelligence")
                build.tree.set_attribute_choice(int(node), name)
                chosen[str(int(node))] = name
            done.append({"attributes": chosen})
        elif kind in ("add_gem", "replace_gem"):
            if bridge is None:
                raise ValueError("gem changes need Path of Building running")
            gem = resolve_gem(bridge, change["name"])
            options = {"level": change.get("level"), "quality": change.get("quality")}
            if kind == "add_gem":
                done.append(live_gems.add_gem(build, int(change["group"]), gem, position=change.get("position"),
                                              **options))
            else:
                done.append(live_gems.replace_gem(build, int(change["group"]), int(change["index"]), gem,
                                                  **options))
        elif kind == "remove_gem":
            done.append(live_gems.remove_gem(build, int(change["group"]), int(change["index"])))
        elif kind == "main_group":
            done.append(live_gems.set_main_group(build, int(change["group"])))
        else:
            raise ValueError(f"unknown change type {kind!r}")
    return done


def _special_passives(bridge: Bridge) -> Dict[str, Any]:
    """PoB's quest reward passives (with their options) and weapon-set-only passives."""
    return bridge.request("look_quests")


def _refuse_weapon_set_only(nodes: List[int], special: Dict[str, Any]) -> None:
    """PoB takes some ascendancy passives only into a weapon set (its AllocNode ignores them
    otherwise): say so instead of doing nothing."""
    only = {int(n["id"]): n.get("name") or str(n["id"]) for n in special.get("weapon_set_only") or []}
    blocked = [f"{only[n]} ({n})" for n in nodes if n in only]
    if blocked:
        raise ValueError("these passives can only be taken into a weapon set; add \"weapon_set\": 1 or 2 "
                         "to the allocate change: " + ", ".join(blocked))


def _weapon_set_number(value: Any) -> int:
    """A change's weapon_set: 0/None for the main tree, else 1-3."""
    if value in (None, 0, "0", ""):
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError("weapon_set must be 1, 2 or 3") from None
    if number not in (1, 2, 3):
        raise ValueError("weapon_set must be 1, 2 or 3")
    return number


def _weapon_set_info(bridge: Bridge, nodes: List[int], weapon_set: int) -> Dict[int, Dict[str, Any]]:
    """PoB's view of the passives (exists, eligible for a weapon set), checking the set exists."""
    reply = bridge.request("look_weapon_set", ids=nodes)
    count = int(reply.get("weapon_set_count") or 2)
    if weapon_set > count:
        raise ValueError(f"the build has {count} weapon sets, so there is no weapon set {weapon_set}")
    info = {int(n["id"]): n for n in reply.get("nodes") or [] if n.get("exists")}
    missing = [n for n in nodes if n not in info]
    if missing:
        raise ValueError("PoB's tree has no passive " + ", ".join(map(str, missing)))
    return info


def _allocate_weapon_set(build: Build, nodes: List[int], weapon_set: int, bridge: Bridge) -> Dict[str, Any]:
    """Allocate passives into a weapon set the way PoB's AllocNode does: passives it keeps in
    the main tree (ascendancy passives other than weapon-set-only ones, keystones, jewel
    sockets) go there; a weapon-set-only passive replaces its siblings in the same set."""
    info = _weapon_set_info(bridge, nodes, weapon_set)
    into, main = [], []
    for node in nodes:
        if info[node].get("can_weapon_set"):
            if build.allocate(node, weapon_set) or build.tree.weapon_sets().get(node) == weapon_set:
                into.append(node)
        elif build.allocate(node):
            main.append(node)
    replaced = []
    only = {int(n["id"]) for n in _special_passives(bridge).get("weapon_set_only") or []}
    chosen = [n for n in into if n in only]
    if chosen:
        siblings = bridge.request("look_weapon_set", ids=sorted(only)).get("nodes") or []
        current = build.tree.weapon_sets()
        for sibling in siblings:
            sid = int(sibling["id"])
            if sid in chosen or current.get(sid) != weapon_set:
                continue
            if any(set(sibling.get("parents") or []) & set(info[c].get("parents") or []) for c in chosen):
                build.deallocate(sid)
                replaced.append(sid)
    out: Dict[str, Any] = {"allocate": into + main, "weapon_set": weapon_set, "in_weapon_set": into}
    if main:
        out["main_tree"] = main
        out["note"] = "PoB keeps ascendancy passives, keystones and jewel sockets in the main tree"
    if replaced:
        out["replaced"] = replaced
    return out


def _move_weapon_set(build: Build, nodes: List[int], target: int, bridge: Bridge) -> Dict[str, Any]:
    """Move allocated passives into weapon set 1-3, or back to the main tree with 0."""
    if target:
        target = _weapon_set_number(target)
        info = _weapon_set_info(bridge, nodes, target)
    else:
        info = _weapon_set_info(bridge, nodes, 1)
    allocated = set(build.tree.nodes())
    not_allocated = [n for n in nodes if n not in allocated]
    if not_allocated:
        raise ValueError("not allocated: " + ", ".join(map(str, not_allocated)) + "; use an allocate change")
    if target:
        kept = [f"{info[n].get('name')} ({n})" for n in nodes if not info[n].get("can_weapon_set")]
        if kept:
            raise ValueError("PoB keeps these in the main tree: " + ", ".join(kept))
    else:
        only = [f"{info[n].get('name')} ({n})" for n in nodes if info[n].get("only_weapon_set")]
        if only:
            raise ValueError("these only work in a weapon set; deallocate them instead: " + ", ".join(only))
    for node in nodes:
        build.tree.set_weapon_set(node, target)
    return {"weapon_set": target, "nodes": nodes}


def _choose_options(build: Build, choices: Any, special: Dict[str, Any]) -> Dict[str, str]:
    """{"node id": "option name"} for pick-one passives: allocate each and choose its option."""
    if not isinstance(choices, dict) or not choices:
        raise ValueError('choose needs nodes: {"node id": "option name"} (build_warnings lists the options)')
    rewards = {int(r["id"]): r for r in special.get("quest_rewards") or [] if r.get("options")}
    chosen: Dict[str, str] = {}
    for node, wanted in choices.items():
        reward = rewards.get(int(node))
        if reward is None:
            raise ValueError(f"node {node} is not a passive with options to choose from")
        text = str(wanted).strip().lower()
        options = reward["options"]
        match = [o for o in options if str(o.get("name", "")).lower() == text or str(o.get("effect_id")) == text]
        if not match:
            match = [o for o in options if text and text in str(o.get("name", "")).lower()]
        if not match:
            match = [o for o in options if text and any(text in str(s).lower() for s in o.get("stats") or [])]
        if len(match) != 1:
            listed = "; ".join(f"{o.get('name')}: {', '.join(o.get('stats') or [])}" for o in options)
            raise ValueError(f"{reward['name']} has no single option matching {wanted!r}; its options: {listed}")
        build.allocate(int(node))
        build.tree.set_variant_choice(int(node), int(match[0]["effect_id"]))
        chosen[str(int(node))] = f"{match[0].get('name')}: {', '.join(match[0].get('stats') or [])}"
    return chosen


def _take_quest_rewards(build: Build, special: Dict[str, Any]) -> Dict[str, Any]:
    """Allocate every quest reward passive with a single reward; pick-one ones are listed,
    since their option is the player's choice (the "choose" change takes it)."""
    taken, choose = [], []
    for reward in special.get("quest_rewards") or []:
        if reward.get("options"):
            if not reward.get("allocated") or not reward.get("chosen"):
                choose.append({"id": reward["id"], "name": reward["name"],
                               "options": [o.get("name") + ": " + ", ".join(o.get("stats") or [])
                                           for o in reward["options"]]})
        elif build.allocate(int(reward["id"])):
            taken.append(f"{reward['name']} ({reward['id']})")
    out: Dict[str, Any] = {"quest_rewards": taken}
    if choose:
        out["choose_next"] = choose
    return out


def _delta(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for key in sorted(set(before) | set(after)):
        a, b = before.get(key), after.get(key)
        row: Dict[str, Any] = {"before": a, "after": b}
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            row["change"] = b - a
            if a:
                row["change_percent"] = round((b - a) / abs(a) * 100, 2)
        out[key] = row
    return out


def _safe(fn, *args: Any, **kwargs: Any) -> Dict[str, Any]:
    try:
        return _clean(fn(*args, **kwargs))
    except BridgeCommandError as exc:
        return {"error": f"Path of Building refused: {exc}"}
    except (PoBUnavailable, LiveError) as exc:
        return {"error": f"Path of Building is not reachable: {exc}",
                "hint": "call pob_status; PoB may be closed, the hooks missing, or the bridge switched off"}
    except (PoBCalcError, PoB2Error, ValueError, KeyError, FileNotFoundError, RuntimeError) as exc:
        return {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - a tool answers, it does not crash the server
        return {"error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------------------
# control
# ---------------------------------------------------------------------------


@mcp.tool()
def pob_status() -> Dict[str, Any]:
    """Is PoB running, are our hooks injected, is the bridge answering and switched on?"""
    def run() -> Dict[str, Any]:
        repaired = control.auto_reinject()
        result = control.status()
        if repaired:
            result["auto_reinjected"] = repaired["message"]
        if result["bridge_listening"]:
            try:
                ping = _request("ping", timeout=5)
                result["bridge"] = {k: ping.get(k) for k in ("bridge", "enabled", "clients", "last_cmd",
                                                              "last_cmd_at", "app", "lookups")}
                on_disk = control.bridge_file_version()
                if on_disk and ping.get("bridge") != on_disk:
                    result["reason"] = (f"PoB runs bridge {ping.get('bridge')} but {on_disk} is installed; "
                                        "restart PoB (pob_restart) to load it")
            except LiveError as exc:
                result["bridge"] = {"error": str(exc)}
        return result
    return _safe(run)


def _guard() -> None:
    """Refuse changes when PoB and our hooks or bridge are out of step (version guard)."""
    repaired = control.auto_reinject()
    if repaired:
        raise RuntimeError(repaired["message"] + "; nothing was changed")
    info = control.version(check_latest=False)
    applied, installed = info.get("hooks_applied_to"), info.get("installed")
    if applied and installed and applied != installed:
        raise RuntimeError(f"Path of Building was updated ({applied} -> {installed}) since the hooks were set "
                           "up; call pob_inject, then pob_restart. Nothing was changed")
    on_disk = control.bridge_file_version()
    if on_disk and control.port_open():
        running = _request("ping", timeout=5).get("bridge")
        if running and running != on_disk:
            raise RuntimeError(f"PoB runs an older bridge ({running}, installed {on_disk}); call pob_restart "
                               "first. Nothing was changed")


def _backup_library_file(path: str) -> Optional[str]:
    """Copy a build from PoB's build folder aside before it is deleted or overwritten."""
    try:
        source = Path(_request("lib_list", recursive=False)["root"]) / (
            path if path.lower().endswith(".xml") else path + ".xml")
    except (KeyError, LiveError):
        return None
    if not source.is_file():
        return None
    return str(backup_build_file(source))


@mcp.tool()
def pob_inject() -> Dict[str, Any]:
    """Add or repair the pob2-mcp hooks in PoB's Modules/Main.lua. Takes effect after a PoB restart."""
    return _safe(control.inject)


@mcp.tool()
def pob_detach() -> Dict[str, Any]:
    """Remove the pob2-mcp hooks from PoB's Modules/Main.lua. Takes effect after a PoB restart."""
    return _safe(control.detach)


@mcp.tool()
def pob_start() -> Dict[str, Any]:
    """Start Path of Building if it is not running, and wait for the bridge."""
    return _safe(control.start)


@mcp.tool()
def pob_stop(force: bool = False) -> Dict[str, Any]:
    """Close Path of Building. PoB asks about unsaved work; force=true kills it (unsaved work is lost)."""
    return _safe(control.stop, force=force)


@mcp.tool()
def pob_restart(force: bool = False) -> Dict[str, Any]:
    """Close and start Path of Building again (needed after pob_inject / pob_detach)."""
    return _safe(control.restart, force=force)


@mcp.tool()
def pob_version(check_latest: bool = True) -> Dict[str, Any]:
    """Installed PoB version, the version the hooks were applied to, and the latest release on GitHub."""
    return _safe(control.version, check_latest=check_latest)


@mcp.tool()
def bridge_switch(on: bool) -> Dict[str, Any]:
    """Switch the bridge on or off. Off: PoB stays open but refuses every build command."""
    return _safe(_request, "enable" if on else "disable")


# ---------------------------------------------------------------------------
# library (PoB's build folder)
# ---------------------------------------------------------------------------


@mcp.tool()
def list_builds(folder: str = "", recursive: bool = True) -> Dict[str, Any]:
    """Builds and folders in PoB's build folder (paths are relative to it)."""
    def run() -> Dict[str, Any]:
        reply = _request("lib_list", folder=folder, recursive=recursive)
        for entry in reply.get("entries", []):
            stamp = entry.pop("modified", None)  # Windows FILETIME (100 ns since 1601)
            if isinstance(stamp, (int, float)) and stamp > 0:
                entry["modified"] = datetime.fromtimestamp(stamp / 1e7 - 11644473600).isoformat(timespec="seconds")
        return reply
    return _safe(run)


@mcp.tool()
def open_build(path: str, discard_unsaved: bool = False) -> Dict[str, Any]:
    """Open a saved build in PoB, e.g. path="guides/Ice Shot". Refuses if the open build has unsaved changes."""
    return _safe(_request, "lib_open", path=path, discard=discard_unsaved)


@mcp.tool()
def new_build(name: str = "Unnamed build", xml: str = "", discard_unsaved: bool = False) -> Dict[str, Any]:
    """Open a new build in PoB: empty, or from build XML. Not saved until save_build_as."""
    return _safe(_request, "lib_new", name=name, xml=xml or None, discard=discard_unsaved)


@mcp.tool()
def save_build_as(path: str, overwrite: bool = False) -> Dict[str, Any]:
    """Save the open build under a new path in PoB's build folder, e.g. "my builds/Ice Shot v2".
    With overwrite=true an existing file is copied to the backups first."""
    def run() -> Dict[str, Any]:
        _guard()
        backup = _backup_library_file(path) if overwrite else None
        result = _request("lib_save_as", path=path, overwrite=overwrite)
        return {**result, "backup": backup} if backup else result
    return _safe(run)


@mcp.tool()
def move_build(path: str, to: str) -> Dict[str, Any]:
    """Rename or move a saved build inside PoB's build folder."""
    def run() -> Dict[str, Any]:
        _guard()
        return _request("lib_move", path=path, to=to)
    return _safe(run)


@mcp.tool()
def delete_build(path: str, confirm: bool = False) -> Dict[str, Any]:
    """Delete a saved build file; a copy goes to the backups. Ask the user, then pass confirm=true."""
    if not confirm:
        return {"error": "not deleted: ask the user, then pass confirm=true (a backup copy is kept)"}

    def run() -> Dict[str, Any]:
        _guard()
        backup = _backup_library_file(path)
        return {**_request("lib_delete", path=path), "backup": backup}
    return _safe(run)


@mcp.tool()
def create_folder(path: str) -> Dict[str, Any]:
    """Create a folder in PoB's build folder."""
    return _safe(_request, "lib_new_folder", path=path)


@mcp.tool()
def delete_folder(path: str, confirm: bool = False) -> Dict[str, Any]:
    """Delete an empty folder in PoB's build folder. Ask the user, then pass confirm=true."""
    if not confirm:
        return {"error": "not deleted: ask the user, then pass confirm=true"}
    return _safe(_request, "lib_delete_folder", path=path)


# ---------------------------------------------------------------------------
# the open build
# ---------------------------------------------------------------------------


@mcp.tool()
def get_build() -> Dict[str, Any]:
    """The open build: file, name, class, ascendancy, level, unsaved changes, skill groups and item slots."""
    def run() -> Dict[str, Any]:
        with LiveSession() as session:
            info = session.info()
            build = Build.loads(session.read_xml())
        items = {}
        for slot, item_id in build.items.slots().items():
            item = build.items.get_item(slot) if item_id not in ("0", "") else None
            if item is not None:
                items[slot] = " / ".join(x for x in (getattr(item, "name", None), getattr(item, "base_type", None)) if x)
        out = {"info": info.raw, "skills": live_gems.read_skill_groups(build),
               "items": items, "passive_nodes": len(build.tree.nodes())}
        sets: Dict[str, List[int]] = {}
        for node, number in sorted(build.tree.weapon_sets().items()):
            sets.setdefault(str(number), []).append(node)
        if sets:
            out["weapon_set_passives"] = sets
        return out
    return _safe(run)


@mcp.tool()
def get_build_xml() -> Dict[str, Any]:
    """The open build as the XML PoB would save."""
    return _safe(lambda: {"xml": _open_xml()})


@mcp.tool()
def get_item(slot: str) -> Dict[str, Any]:
    """The full item text in a slot of the open build (e.g. "Helmet", "Weapon 1", "Ring 2")."""
    def run() -> Dict[str, Any]:
        item = Build.loads(_open_xml()).items.get_item(slot)
        return {"slot": slot, "text": _item_text(item.raw_text) if item else None}
    return _safe(run)


@mcp.tool()
def get_stats(fields: Optional[List[str]] = None, xml: str = "", skills: bool = True) -> Dict[str, Any]:
    """PoB's numbers for the open build (or for build XML you pass).

    fields: keys of PoB's output (e.g. ["TotalDPS", "Life"]); default is a headline
    set; ["*"] returns everything.
    skills: also return each skill group's own numbers (damage, speed, hit chance, cost)
    under "skills", so a build with several attacks shows what each one does.
    """
    return _safe(lambda: {"source": "Path of Building", **_calc(xml or _open_xml(), fields, skills)})


@mcp.tool()
def edit_build(changes: List[Dict[str, Any]], save: bool = False) -> Dict[str, Any]:
    """Apply changes to the open build in PoB, then return PoB's new numbers.

    Each change is one of:
      {"type": "item", "slot": "Helmet", "text": "<full item text>"}
      {"type": "equip", "slot": "Ring 2", "item_id": 7}: wear an item the build already
          stores, by its id (optimize_build gives it); the item that was in the slot stays stored
      {"type": "remove_item", "slot": "Ring 2"}
      {"type": "level", "value": 90}
      {"type": "allocate" | "deallocate", "nodes": [12345, ...]}
      {"type": "allocate", "nodes": [...], "weapon_set": 1}: take passives into weapon set
          1-3 (PoB's weapon-set points; they count only while that set is in use). PoB keeps
          ascendancy passives, keystones and jewel sockets in the main tree; the Master at
          Arms passives that only work in a weapon set need weapon_set
      {"type": "weapon_set", "nodes": [...], "weapon_set": 2}: move allocated passives to
          another weapon set, or back to the main tree with 0
      {"type": "quest_rewards"}: take every quest reward passive with a single reward
          (free, standing alone on the tree); pick-one rewards come back in `choose_next`
      {"type": "choose", "nodes": {"22820": "Kabala Clan Relic"}}: take a pick-one passive
          (quest rewards such as Clan Relics or the Tattoos) with that option, by its name,
          effect id or a word of its stats (build_warnings lists the options)
      {"type": "attributes", "nodes": {"12345": "Dexterity"}}: the attribute an
          Attribute passive gives (Strength, Dexterity or Intelligence)
      {"type": "config", "name": "enemyLevel", "value": 84}
      {"type": "add_gem", "group": 1, "name": "Martial Tempo", "level": 20, "quality": 0}
      {"type": "replace_gem", "group": 1, "index": 2, "name": "...", "level": 20}
      {"type": "remove_gem", "group": 1, "index": 3}
      {"type": "main_group", "group": 2}
    Groups and indexes are 1-based (see get_build). save=true also writes the file.
    """
    return _safe(lambda: _edit_live(changes, save))


def _edit_live(changes: List[Dict[str, Any]], save: bool = False) -> Dict[str, Any]:
    """Apply a change list to the open build in PoB, with an undo step and PoB's before/after."""
    _guard()
    with LiveSession() as session:
        original = session.read_xml()
        before = _calc(original)["stats"]
        build = Build.loads(original)
        applied = _apply_changes(build, changes, session.bridge)
        info = session.info()
        try:
            pushed = session.push(build, save=save)
        except Exception:
            _rollback(session, original)
            raise
        snapshot = undo.push(original, file=info.file, name=info.name, changes=applied)
        after = _calc(session.read_xml())["stats"]
    return {"applied": applied, "saved": bool(pushed.saved), "notes": pushed.notes,
            "undo": f"undo_edit restores the build as it was (step {snapshot})",
            "stats": _delta(before, after)}


def _rollback(session: LiveSession, original: str) -> None:
    """Put the build back after a failed push, so a half-applied edit never stays."""
    try:
        session.push(Build.loads(original), save=False, verify=False)
    except Exception:  # noqa: BLE001 - the original error is the one to report
        pass


def _apply_winner(answer: Dict[str, Any], apply: int) -> None:
    """optimize_*'s `apply`: put result number `apply` into the open build (not saved) and
    add PoB's before/after and the undo step to the answer."""
    if not apply:
        return
    results = answer.get("results") or []
    if not results:
        answer["applied"] = {"error": "nothing was applied: the search found no change that helps"}
        return
    if not 1 <= apply <= len(results):
        answer["applied"] = {"error": f"nothing was applied: apply is a rank from 1 to {len(results)}"}
        return
    result = _edit_live(results[apply - 1]["changes"], save=False)
    result["rank"] = apply
    answer["applied"] = result


@mcp.tool()
def undo_edit() -> Dict[str, Any]:
    """Undo the last edit_build / set_config on the open build (several steps are kept).

    Restores the build as it was before that edit, in PoB; not written to disk.
    Refuses if a different build is open now.
    """
    def run() -> Dict[str, Any]:
        step = undo.peek()
        if step is None:
            return {"error": "nothing to undo"}
        _guard()
        with LiveSession() as session:
            info = session.info()
            if (info.file or None) != (step.get("file") or None):
                return {"error": f"the last edit was made to {step.get('name') or 'another build'}, "
                                 f"but {info.name or 'a different build'} is open now; open that build first"}
            current = session.read_xml()
            before = _calc(current)["stats"]
            session.push(Build.loads(step["xml"]), save=False)
            undo.pop()
            after = _calc(session.read_xml())["stats"]
        return {"undone": step.get("changes"), "steps_left": undo.count(), "stats": _delta(before, after)}
    return _safe(run)


@mcp.tool()
def save_build() -> Dict[str, Any]:
    """Write the open build to its file (PoB's own save; a backup copy is kept)."""
    def run() -> Dict[str, Any]:
        _guard()
        with LiveSession() as session:
            return session.save()
    return _safe(run)


# ---------------------------------------------------------------------------
# compare (never touches the open build)
# ---------------------------------------------------------------------------


@mcp.tool()
def compare_changes(changes: List[Dict[str, Any]], fields: Optional[List[str]] = None) -> Dict[str, Any]:
    """What-if: PoB's numbers for the open build before and after `changes` (same shapes as edit_build).

    The open build is not changed; PoB calculates a hidden copy.
    """
    def run() -> Dict[str, Any]:
        with Bridge() as bridge:
            xml = bridge.read()
            build = Build.loads(xml)
            applied = _apply_changes(build, changes, bridge)
        before = _calc(xml, fields)["stats"]
        after = _calc(build.to_xml(), fields)["stats"]
        return {"source": "Path of Building", "applied": applied, "stats": _delta(before, after)}
    return _safe(run)


@mcp.tool()
def compare_options(options: Dict[str, List[Dict[str, Any]]], fields: Optional[List[str]] = None,
                    sort_by: str = "") -> Dict[str, Any]:
    """Try several alternatives at once: {"option name": [changes...], ...} (shapes as edit_build).

    PoB calculates each on a hidden copy of the open build; nothing is changed. Returns
    the current numbers and each option's numbers and difference, best first when
    sort_by names a stat (e.g. "CombinedDPS", "Life").
    """
    def run() -> Dict[str, Any]:
        with Bridge() as bridge:
            xml = bridge.read()
            variants = {}
            for name, changes in options.items():
                build = Build.loads(xml)
                variants[name] = (_apply_changes(build, changes, bridge), build.to_xml())
        current = _calc(xml, fields)["stats"]
        results = []
        for name, (applied, variant_xml) in variants.items():
            stats = _calc(variant_xml, fields)["stats"]
            results.append({"option": name, "applied": applied, "stats": _delta(current, stats)})
        if sort_by:
            def key(row: Dict[str, Any]) -> float:
                value = row["stats"].get(sort_by, {}).get("after")
                return value if isinstance(value, (int, float)) else float("-inf")
            results.sort(key=key, reverse=True)
        return {"source": "Path of Building", "current": current, "options": results}
    return _safe(run)


#: most trials one evaluate_many call accepts
MAX_TRIALS = 1000
#: most candidates one rank_* call measures (PoB's lookups return at most 5000)
MAX_RANK_TRIALS = 5000
_TRIAL_KEYS = {"name", "allocate", "weapon_set", "deallocate", "attributes", "gems", "new_groups", "item",
               "remove_item", "anoint", "mods"}
_ATTRIBUTES = {"strength": "Strength", "dexterity": "Dexterity", "intelligence": "Intelligence",
               "str": "Strength", "dex": "Dexterity", "int": "Intelligence"}


def _lua_trial(bridge: Bridge, index: int, trial: Dict[str, Any]) -> Dict[str, Any]:
    """One evaluate_many trial in the shape the bridge's what-if calculator takes."""
    if not isinstance(trial, dict):
        raise ValueError(f"trial {index} must be an object")
    unknown = sorted(set(trial) - _TRIAL_KEYS)
    if unknown:
        raise ValueError(f"trial {index} has unknown key(s) {', '.join(unknown)}; use {', '.join(sorted(_TRIAL_KEYS))}")
    out: Dict[str, Any] = {}
    if trial.get("allocate"):
        out["add"] = [int(n) for n in trial["allocate"]]
        if trial.get("weapon_set"):
            out["alloc_mode"] = _weapon_set_number(trial["weapon_set"])
    if trial.get("deallocate"):
        out["remove"] = [int(n) for n in trial["deallocate"]]
    if trial.get("attributes"):
        attributes = {}
        for node, attr in trial["attributes"].items():
            name = _ATTRIBUTES.get(str(attr).strip().lower())
            if not name:
                raise ValueError(f"trial {index}: attribute for node {node} must be Strength, Dexterity or Intelligence")
            attributes[str(int(node))] = name
        out["attributes"] = attributes
    if trial.get("new_groups"):
        out["groups"] = [[resolve_gem(bridge, name)["gem_id"] for name in names] for names in trial["new_groups"]]
    if trial.get("gems"):
        gems = []
        for entry in trial["gems"]:
            if not isinstance(entry, dict) or "group" not in entry or "slot" not in entry:
                raise ValueError(f"trial {index}: each gem change needs group, slot and gem (a name, or null to remove)")
            gem_id = resolve_gem(bridge, entry["gem"])["gem_id"] if entry.get("gem") else ""
            row: List[Any] = [int(entry["group"]), int(entry["slot"]), gem_id]
            if entry.get("level") is not None:
                row.append(int(entry["level"]))
            gems.append(row)
        out["gems"] = gems
    if trial.get("item"):
        item = trial["item"]
        if not isinstance(item, dict) or not item.get("slot") or not item.get("text"):
            raise ValueError(f"trial {index}: item needs slot and text")
        out["item"] = {"slot": str(item["slot"]), "text": _item_text(item["text"])}
    if trial.get("remove_item") not in (None, ""):
        if "item" in out or trial.get("anoint") not in (None, ""):
            raise ValueError(f"trial {index}: give remove_item, item or anoint, not more than one")
        if not isinstance(trial["remove_item"], str):
            raise ValueError(f"trial {index}: remove_item is a slot name, e.g. \"Helmet\"")
        out["remove_item"] = trial["remove_item"].strip()
    if trial.get("anoint") not in (None, ""):
        if "item" in out:
            raise ValueError(f"trial {index}: give item or anoint, not both")
        anoint = trial["anoint"]
        if not isinstance(anoint, dict):
            anoint = {"node": anoint}
        if anoint.get("node") in (None, ""):
            raise ValueError(f"trial {index}: anoint needs a notable (name or node id)")
        node = anoint["node"]
        out["anoint"] = {"slot": str(anoint.get("slot") or "Amulet"),
                         "node": int(node) if str(node).isdigit() else str(node)}
    if trial.get("mods"):
        mods = trial["mods"]
        if isinstance(mods, str):
            mods = [mods]
        if not isinstance(mods, list) or not all(isinstance(m, str) and m.strip() for m in mods):
            raise ValueError(f"trial {index}: mods is a list of modifier lines, e.g. [\"+20% to Fire Resistance\"]")
        out["mods"] = [m.strip() for m in mods]
    if not out:
        raise ValueError(f"trial {index} changes nothing; give allocate, deallocate, gems, new_groups, item, "
                         "remove_item, anoint or mods")
    return out


#: most results one call re-checks with PoB's full calculation (each takes about 0.5 s)
MAX_VERIFY = 25
#: a verified stat matches when full and fast differ by at most this fraction (or 0.01)
VERIFY_TOLERANCE = 0.001


def _same(fast: Any, full: Any) -> bool:
    if not isinstance(fast, (int, float)) or not isinstance(full, (int, float)):
        return fast == full
    return abs(fast - full) <= max(0.01, VERIFY_TOLERANCE * abs(full))


def _verify_note(checked: int, mismatched: int, base_ok: bool) -> str:
    if not checked:
        return "nothing was re-checked"
    if not mismatched and base_ok:
        return (f"PoB's full calculation agrees with the fast one for the {checked} result(s) re-checked")
    parts = []
    if mismatched:
        parts.append(f"{mismatched} of {checked} re-checked result(s) differ")
    if not base_ok:
        parts.append("the build's own numbers differ")
    return ("PoB's full calculation and the fast one disagree: " + "; ".join(parts)
            + ". Trust the full numbers (`verified`)")


def _config_settings(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Configuration options for a measurement only, checked against PoB's list like set_config."""
    if not config:
        return {}
    known = _request("look_config", vars=list(config), limit=200)
    options = {option["var"]: option for option in known.get("options", [])}
    unknown = [var for var in config if var not in options]
    if unknown:
        raise ValueError(f"PoB has no config option {', '.join(unknown)}; use list_config to find the var")
    return {var: _config_value(options[var], value) for var, value in config.items()}


def _evaluate(trials: List[Dict[str, Any]], fields: Optional[List[str]], config: Optional[Dict[str, Any]],
              verify: int = 0, score: Any = None, max_trials: int = MAX_TRIALS,
              objective: Optional[Objective] = None) -> Dict[str, Any]:
    """Run trials with PoB's fast calculator; re-check the `verify` best by `score(index, stats)`
    (None = not a candidate) with PoB's full calculation. Rows keep the trials' order.
    With an active `objective`, each row also gets its `score` and the limits it `breaks`."""
    if not trials:
        raise ValueError("give at least one trial")
    if len(trials) > max_trials:
        raise ValueError(f"at most {max_trials} trials per call; split the list")
    if verify < 0 or verify > MAX_VERIFY:
        raise ValueError(f"verify is 0 to {MAX_VERIFY} (each re-check takes about 0.5 s)")
    keys = list(fields) if fields else list(HEADLINE)
    if objective is not None and not objective.active:
        objective = None
    if objective is not None:
        keys = objective.keys(keys)
    settings = _config_settings(config)
    verification: Optional[Dict[str, Any]] = None
    with Bridge(timeout=120.0) as bridge:
        xml = bridge.read()
        lua_trials = []
        for i, trial in enumerate(trials, 1):
            try:
                lua_trials.append(_lua_trial(bridge, i, trial))
            except (PoB2Error, KeyError, TypeError) as exc:
                raise ValueError(f"trial {i}: {exc}") from exc
        with WhatIf(xml, fields=keys, bridge=bridge, config=settings or None) as wi:
            base = dict(wi.base)
            if objective is not None:
                objective.check(base)
            gap = {k: v for k, v in (getattr(wi, "baseline_gap", None) or {}).items() if k in keys}
            results = wi.eval(lua_trials, dedupe=True)
            if verify:
                scored = []
                for i, result in enumerate(results):
                    value = score(i, result.get("out") or {}, base) if result.get("ok") else None
                    if isinstance(value, (int, float)):
                        scored.append((value, i))
                picked = [i for _, i in sorted(scored, key=lambda t: t[0], reverse=True)[:verify]]
                started = datetime.now()
                full_base, checks = wi.check([lua_trials[i] for i in picked])
                verification = {"full_base": full_base, "checks": dict(zip(picked, checks)),
                                "seconds": round((datetime.now() - started).total_seconds(), 1)}
    rows: List[Dict[str, Any]] = []
    for i, (trial, result) in enumerate(zip(trials, results), 1):
        row: Dict[str, Any] = {"index": i}
        if trial.get("name"):
            row["name"] = trial["name"]
        if result.get("ok"):
            stats = result.get("out") or {}
            row.update(ok=True, stats=stats, change={
                k: {"after": v, "change": v - base[k]} for k, v in stats.items()
                if k in base and v != base[k]})
            if "same_as" in result:
                row["same_as"] = result["same_as"]
            if result.get("orphaned"):
                row["orphaned"] = result["orphaned"]
            _judge(row, stats, base, objective)
        else:
            row.update(ok=False, error=result.get("error", "PoB could not calculate this trial"))
        rows.append(row)
    answer: Dict[str, Any] = {"source": "Path of Building", "base": base, "trials": len(trials), "rows": rows}
    if objective is not None:
        answer["objective"] = objective.summary(base)
    if gap:
        answer["baseline_gap"] = {"note": "PoB's first calculation of the freshly loaded build differed from its "
                                          "second; every figure here uses the second.",
                                  "fields": {k: {"first": a, "second": b} for k, (a, b) in gap.items()}}
    if verification is not None:
        full_base = verification["full_base"]
        base_diff = {k: {"fast": base[k], "full": full_base.get(k)} for k in base if not _same(base[k], full_base.get(k))}
        mismatched = 0
        for i, check in verification["checks"].items():
            row = rows[i]
            if not check.get("ok"):
                row["verified"] = {"ok": False, "error": check.get("error", "PoB could not calculate this change")}
                mismatched += 1
                continue
            full = check.get("out") or {}
            diff = {k: {"fast": v, "full": full.get(k)} for k, v in row["stats"].items() if not _same(v, full.get(k))}
            entry: Dict[str, Any] = {"ok": True, "matches": not diff}
            if diff:
                mismatched += 1
                entry["differences"] = diff
                entry["change"] = {k: {"after": v, "change": v - full_base[k]} for k, v in full.items()
                                   if k in full_base and v != full_base[k]}
                if objective is not None and all(k in full_base for k in objective.keys([])):
                    _judge(entry, full, full_base, objective)
            row["verified"] = entry
        answer["verification"] = {"checked": len(verification["checks"]), "mismatched": mismatched,
                                  "base_matches": not base_diff, "seconds": verification["seconds"],
                                  "note": _verify_note(len(verification["checks"]), mismatched, not base_diff)}
        if base_diff:
            answer["verification"]["base_differences"] = base_diff
            answer["verification"]["full_base"] = full_base
    return answer


def _judge(entry: Dict[str, Any], stats: Dict[str, Any], base: Dict[str, Any],
           objective: Optional[Objective]) -> None:
    """Score a result and list the limits it breaks (only when goals or limits were given)."""
    if objective is None:
        return
    if objective.weighted:
        entry["score"] = objective.score(stats, base)
    if objective.limits:
        broken = objective.breaks(stats, base)
        entry["meets_limits"] = not broken
        if broken:
            entry["breaks"] = broken


@mcp.tool()
def evaluate_many(trials: List[Dict[str, Any]], fields: Optional[List[str]] = None,
                  config: Optional[Dict[str, Any]] = None, sort_by: str = "",
                  limit: int = 0, verify: int = 0, goals: Optional[Dict[str, float]] = None,
                  limits: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Try many independent changes to the open build at once with PoB's fast calculator
    (the one behind its node power and gem sorting): about 5 ms per passive, 9 ms per gem
    swap. The open build is not changed; nothing is saved.

    Each trial is measured on its own against the build as it is now. Keys (all optional
    except that a trial must change something):
      name         label echoed back
      allocate     passive node ids to add (see find_passives / passive_path)
      weapon_set   1-3: the allocate passives go into that weapon set (as PoB's tree puts them)
      deallocate   allocated node ids to remove; passives that would lose their connection
                   to the tree go too and are listed in `orphaned`. A node that is not
                   allocated is refused
      attributes   {"node id": "Strength"|"Dexterity"|"Intelligence"} for an added Attribute
                   node (otherwise PoB's own default, Strength)
      gems         [{"group": 1, "slot": 2, "gem": "Spark", "level": 18}]: put the gem in that
                   socket group slot (1-based; one past the end adds; "gem": null removes)
      new_groups   [["Spark", "Added Cold Damage"]]: add socket groups; later trials in the
                   same list address them as the next group number
      item         {"slot": "Helmet", "text": "<item text>"}: replace the item in that slot
      remove_item  "Helmet": empty that item slot (equipment or jewel socket)
      anoint       "Notable name" or node id, or {"node": ..., "slot": "Amulet"}: anoint the
                   item in that slot (default Amulet) with the notable, replacing its anoint
      mods         ["+100 to maximum Life"]: add these modifier lines, as PoB's
                   Configuration tab "Custom Modifiers" does (a line PoB does not
                   understand is refused)
    `fields` are PoB stat names (default: the get_stats headline list). `config` is
    {"var": value} Configuration options for the measurement only (e.g. {"enemyIsBoss":
    "None"}), checked like set_config. `sort_by` orders trials best first by that stat (PoB's value, so a trial that
    leaves it unchanged ranks by base);
    `limit` keeps the first N after sorting (0 = all, at most 1000 trials per call).
    `verify` re-checks the first N trials (best first with sort_by) with PoB's full
    calculation on a fresh copy of the build, about 0.5 s each (0 = off, at most 25).
    `goals` ranks by several stats at once instead of sort_by: {"CombinedDPS": 1,
    "TotalEHP": 0.5} scores each trial as the sum of each stat's percent change times its
    weight (negative weight: less is better); rows get `score`, best first.
    `limits` are conditions a trial must keep, each one of
      {"stat": "Life", "at_least": 4000}      (or "at_most"; the bound may be a stat name)
      {"stat": "TotalEHP", "max_drop_percent": 5}   (or "max_drop": an amount)
      {"capped": "elemental"}                 resistances at their cap ("all" adds chaos,
                                              or a list such as ["Fire", "Cold"])
    Rows get `meets_limits` and, when false, `breaks`; sorted rows that break a limit come
    last. A limit the build already breaks only asks that a trial does not make it worse.

    Returns the current numbers (`base`) and, per trial, only the stats that differ from base
    (`change`: after and change). A trial PoB cannot calculate has `ok: false` and the reason.
    Trials on identical passives share one result (`same_as`). A re-checked trial has
    `verified` (`matches`, and when they differ the full numbers and their `change`), and
    `verification` sums it up.
    """
    def run() -> Dict[str, Any]:
        if sort_by and goals:
            raise ValueError("give sort_by (one stat) or goals (several), not both")
        objective = Objective.parse(sort_by or None, goals, limits)

        def score(i: int, stats: Dict[str, Any], base: Dict[str, Any]) -> Optional[float]:
            if objective.limits and objective.breaks(stats, base):
                return None
            if goals:
                return objective.score(stats, base)
            if sort_by:
                value = stats.get(sort_by)
                return value if isinstance(value, (int, float)) else None
            return -i
        answer = _evaluate(trials, fields, config, verify=verify, score=score, objective=objective)
        rows = answer.pop("rows")
        for row in rows:
            row.pop("stats", None)
        if sort_by or goals:
            def key(row: Dict[str, Any]) -> Tuple[bool, float]:
                if not row.get("ok"):
                    return (False, float("-inf"))
                if goals:
                    value = row.get("score")
                else:
                    value = row.get("change", {}).get(sort_by, {}).get("after", answer["base"].get(sort_by))
                return (row.get("meets_limits", True),
                        value if isinstance(value, (int, float)) else float("-inf"))
            rows.sort(key=key, reverse=True)
        if limit and limit > 0:
            rows = rows[:limit]
        return {**answer, "results": rows}
    return _safe(run)


def _rank_rows(results: Dict[str, Any], metric: str, objective: Optional[Objective] = None) -> Dict[str, Any]:
    """Check the metric is one PoB reports for this build, and give each re-checked row
    whose full numbers differ its full `gain` (with goals, _evaluate gave it a `score`)."""
    if objective is not None and objective.weighted:
        return results
    if metric not in results["base"]:
        raise ValueError(f"PoB has no stat {metric} for this build; try CombinedDPS, TotalEHP, Life or EnergyShield")
    for row in results["rows"]:
        verified = row.get("verified")
        if verified and "change" in verified:
            verified["gain"] = verified["change"].get(metric, {}).get("change", 0)
    return results


def _objective_value(objective: Objective, stats: Dict[str, Any], base: Dict[str, Any],
                     skip_broken: bool = True) -> Optional[float]:
    """A trial's ranking value for verification: the metric's change, or the goals' weighted
    score; None when it cannot be judged or (with skip_broken) breaks a limit."""
    if not objective.weighted and objective.metric not in base:
        return None
    if objective.weighted and any(s not in base for s in objective.goals):
        return None
    if skip_broken and objective.limits and objective.breaks(stats, base):
        return None
    value = objective.score(stats, base)
    return value if math.isfinite(value) else None


def _changed_score(objective: Objective):
    """Rank score for verification: the objective's value, only for trials that change something."""
    def score(i: int, stats: Dict[str, Any], base: Dict[str, Any]) -> Optional[float]:
        if not any(k in base and v != base[k] for k, v in stats.items()):
            return None
        return _objective_value(objective, stats, base)
    return score


def _row_value(row: Dict[str, Any], objective: Objective) -> float:
    """What a measured row is ranked by: the goals' `score`, or the metric's change."""
    if not row.get("ok"):
        return float("-inf")
    if objective.weighted:
        return row.get("score", float("-inf"))
    return _gain(row, objective.metric)


def _judged(entry: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    """Copy a row's goals score and limit check into an answer row."""
    for key in ("score", "meets_limits", "breaks"):
        if key in row:
            entry[key] = row[key]
    return entry


def _with_verified(entry: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    if "verified" in row:
        entry["verified"] = row["verified"]
    return entry


def _better_first(field: str):
    """Sort key, use with reverse=True: rows that keep the limits first, then by `field`."""
    return lambda r: (r.get("meets_limits", True), r.get(field, float("-inf")))


def _head(metric: str, objective: Objective, answer: Dict[str, Any]) -> Dict[str, Any]:
    """The answer's opening keys: the metric, or (with goals or limits) the objective."""
    out: Dict[str, Any] = {"source": "Path of Building"}
    if not objective.weighted:
        out["metric"] = metric
    if "objective" in answer:
        out["objective"] = answer["objective"]
    return out


def _verify_count(verify: int, limit: int) -> int:
    return min(verify, limit) if limit > 0 else verify


def _gain(row: Dict[str, Any], metric: str) -> float:
    return row.get("change", {}).get(metric, {}).get("change", 0) if row.get("ok") else float("-inf")


def _percent(change: float, base: float) -> Optional[float]:
    return round(change / abs(base) * 100, 2) if base else None


def _reachable(bridge: Bridge, kinds: List[str], max_path_cost: int) -> Tuple[List[Dict[str, Any]],
                                                                         List[List[Dict[str, Any]]]]:
    """Unallocated passives of the given types within `max_path_cost` points of the open
    build's tree, and each one's path (PoB's steps, the node itself last)."""
    candidates: List[Dict[str, Any]] = []
    for kind in dict.fromkeys(kinds):
        reply = bridge.request("look_passives", type=kind, unallocated=True, limit=5000, rank=True)
        candidates += [n for n in reply.get("passives", [])
                       if n.get("points_needed") and n["points_needed"] <= max_path_cost]
    candidates = list({n["id"]: n for n in candidates}.values())
    if not candidates:
        return [], []
    found = bridge.request("look_path", nodes=[str(n["id"]) for n in candidates]).get("paths", [])
    return candidates, [list(path.get("path") or []) for path in found]


@mcp.tool()
def rank_passives(metric: str = "CombinedDPS", max_path_cost: int = 3, types: Optional[List[str]] = None,
                  fields: Optional[List[str]] = None, config: Optional[Dict[str, Any]] = None,
                  rank_by: str = "gain", limit: int = 15, verify: int = 5,
                  goals: Optional[Dict[str, float]] = None,
                  limits: Optional[List[Dict[str, Any]]] = None, weapon_set: int = 0) -> Dict[str, Any]:
    """Which unallocated passives help most: every reachable one within `max_path_cost`
    points, measured on its own with its whole path, against the open build as it is now.

    weapon_set: 1-3 measures each passive taken into that weapon set (PoB's weapon-set
    points; it counts only while that weapon set is in use); rows then carry `weapon_set`
    for the allocate change.

    metric: a PoB stat ("CombinedDPS", "TotalEHP", "Life", "EnergyShield", ...).
    types: any of Notable, Keystone, Normal (default Notable and Keystone).
    rank_by: "gain" (largest total change) or "per_point" (change per point spent).
    fields / config: as evaluate_many (other stats to report; options for the measurement only).
    Nothing is changed or saved. Each row has the node, its points, the path (ready for
    an `allocate` change), the metric's change, and every other reported stat that moved.
    A key stat can drop for a node with downsides; those rows show it as a negative change.
    verify: the best N are re-checked with PoB's full calculation (see evaluate_many).
    goals / limits: rank by several stats and keep conditions, as evaluate_many (goals
    replace metric; rows get `score` and, per_point, `score_per_point`; rows that break a
    limit come last with `breaks`).
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        if max_path_cost < 1:
            raise ValueError("max_path_cost must be at least 1")
        if rank_by not in ("gain", "per_point"):
            raise ValueError('rank_by is "gain" or "per_point"')
        set_number = _weapon_set_number(weapon_set)
        wanted = [t.strip().lower() for t in (types or ["Notable", "Keystone"])]
        known = {"notable": "Notable", "keystone": "Keystone", "normal": "Normal"}
        bad = [t for t in wanted if t not in known]
        if bad:
            raise ValueError(f"unknown passive type {', '.join(bad)}; use Notable, Keystone or Normal")
        with Bridge(timeout=60.0) as bridge:
            candidates, found = _reachable(bridge, [known[t] for t in wanted], max_path_cost)
        if not candidates:
            return {"source": "Path of Building", "metric": metric, "candidates": 0, "results": []}
        paths = [[step["id"] for step in path] for path in found]
        keys = objective.keys(fields or HEADLINE)
        trials = [{"name": n["name"], "allocate": p} for n, p in zip(candidates, paths) if p]
        if set_number:
            for trial in trials:
                trial["weapon_set"] = set_number

        def score(i: int, stats: Dict[str, Any], base: Dict[str, Any]) -> Optional[float]:
            value = _objective_value(objective, stats, base)
            if value is None:
                return None
            return value / len(trials[i]["allocate"]) if rank_by == "per_point" else value
        answer = _rank_rows(_evaluate(trials, keys, config, verify=_verify_count(verify, limit), score=score,
                                      max_trials=MAX_RANK_TRIALS, objective=objective), metric, objective)
        base = answer["base"]
        by_name = {}
        for node, path in zip(candidates, paths):
            by_name.setdefault(node["name"], []).append((node, path))
        rows = []
        for row in answer["rows"]:
            node, path = by_name[row["name"]].pop(0)
            out: Dict[str, Any] = {"node": node["id"], "name": node["name"], "type": node["type"],
                                   "points": len(path), "stats": node.get("stats"),
                                   "allocate": path, "ok": row.get("ok", False)}
            if set_number:
                out["weapon_set"] = set_number
            if row.get("ok") and objective.weighted:
                out["score"] = row["score"]
                out["score_per_point"] = round(row["score"] / len(path), 4)
                out["changes"] = dict(row["change"])
            elif row.get("ok"):
                gain = _gain(row, metric)
                out["gain"] = gain
                out["gain_percent"] = _percent(gain, base[metric])
                out["per_point"] = gain / len(path)
                out["changes"] = {k: v for k, v in row["change"].items()}
            else:
                out["error"] = row.get("error")
            rows.append(_with_verified(_judged(out, row), row))
        field = {("gain", False): "gain", ("per_point", False): "per_point",
                 ("gain", True): "score", ("per_point", True): "score_per_point"}[rank_by, objective.weighted]
        rows.sort(key=_better_first(field), reverse=True)
        result = {**_head(metric, objective, answer), "rank_by": rank_by, "base": base,
                  "candidates": len(trials), "results": rows[:limit] if limit > 0 else rows}
        if "verification" in answer:
            result["verification"] = answer["verification"]
        return result
    return _safe(run)


@mcp.tool()
def rank_supports(group: int, metric: str = "CombinedDPS", fields: Optional[List[str]] = None,
                  config: Optional[Dict[str, Any]] = None, query: str = "", limit: int = 15,
                  verify: int = 5, goals: Optional[Dict[str, float]] = None,
                  limits: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Which support gem helps most when added to a socket group (1-based, as get_build
    lists them): every support PoB knows is tried on its own, one past the group's last slot,
    against the open build as it is now. Supports that change nothing (they do not fit the
    skill) are left out. Nothing is changed or saved.

    metric: a PoB stat ("CombinedDPS", "TotalEHP", "Life", ...). query narrows the supports
    by name or tag ("cold", "projectile"). fields / config: as evaluate_many.
    This ranks additions, not replacements: the group's slots are not freed (use
    evaluate_many with a `gems` change for a swap).
    verify: the best N are re-checked with PoB's full calculation (see evaluate_many).
    goals / limits: as evaluate_many (goals replace metric; rows that break a limit come last).
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        groups = live_gems.read_skill_groups(Build.loads(_open_xml()))
        active = next((s for s in groups["skill_sets"] if s.get("active")), None)
        found = next((g for g in (active or {}).get("groups", []) if g["index"] == group), None)
        if found is None:
            raise ValueError(f"the open build has no socket group {group}")
        present = {g["name"].lower() for g in found["gems"]}
        with Bridge(timeout=60.0) as bridge:
            reply = bridge.request("look_gems", query=query, support=True, limit=5000, rank=True)
        supports = [g for g in reply.get("gems", []) if g["name"].lower() not in present]
        if not supports:
            return {"source": "Path of Building", "metric": metric, "group": group, "candidates": 0, "results": []}
        slot = found["gem_count"] + 1
        keys = objective.keys(fields or HEADLINE)
        trials = [{"name": g["name"], "gems": [{"group": group, "slot": slot, "gem": g["name"]}]} for g in supports]
        answer = _rank_rows(_evaluate(trials, keys, config, verify=_verify_count(verify, limit),
                                      score=_changed_score(objective), max_trials=MAX_RANK_TRIALS,
                                      objective=objective), metric, objective)
        base = answer["base"]
        rows, failed = [], 0
        for row in answer["rows"]:
            if not row.get("ok"):
                failed += 1
                continue
            if not row["change"]:
                continue
            entry: Dict[str, Any] = {"support": row["name"]}
            if not objective.weighted:
                gain = _gain(row, metric)
                entry.update(gain=gain, gain_percent=_percent(gain, base[metric]))
            entry["changes"] = row["change"]
            rows.append(_with_verified(_judged(entry, row), row))
        rows.sort(key=_better_first("score" if objective.weighted else "gain"), reverse=True)
        out = {**_head(metric, objective, answer), "group": group, "base": base,
               "candidates": len(trials), "that_change_something": len(rows),
               "results": rows[:limit] if limit > 0 else rows}
        if failed:
            out["could_not_calculate"] = failed
        if "verification" in answer:
            out["verification"] = answer["verification"]
        return out
    return _safe(run)


@mcp.tool()
def rank_anoints(metric: str = "CombinedDPS", slot: str = "Amulet", query: str = "",
                 nodes: Optional[List[Any]] = None, fields: Optional[List[str]] = None,
                 config: Optional[Dict[str, Any]] = None, limit: int = 15, verify: int = 5,
                 goals: Optional[Dict[str, float]] = None,
                 limits: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Which anoint helps most: the item in `slot` (default Amulet) is anointed with each
    candidate notable in turn, replacing its current anoint, and measured against the open
    build as it is now. Nothing is changed or saved.

    Candidates are the notables PoB's own Anoint button offers (those with an emotion
    recipe), minus allocated ones and the current anoint. When PoB has no anoint list for
    the build's tree version, every unallocated notable is a candidate and the answer says
    so (`anoint_list: false`): check in game that a pick can be anointed.
    metric: a PoB stat ("CombinedDPS", "TotalEHP", "Life", ...). query narrows candidates
    by name or stat text ("life", "cold"). nodes: measure only these notables (names or
    ids). fields / config: as evaluate_many. Anoints that change nothing are left out.
    verify: the best N are re-checked with PoB's full calculation (see evaluate_many).
    goals / limits: as evaluate_many (goals replace metric; rows that break a limit come last).
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        with Bridge(timeout=60.0) as bridge:
            info = bridge.request("look_anoints", slot=slot, query=query)
            item = info.get("item")
            if not item:
                raise ValueError(f"there is no item in {slot}; an anoint needs one")
            if not item.get("anointable"):
                raise ValueError(f"{item.get('name') or 'the item in ' + slot} cannot be anointed")
            current = {str(a).lower() for a in (item.get("anoints") or [])}
            has_list = bool(info.get("has_list"))
            if nodes:
                notables = bridge.request("look_passives", type="Notable", limit=5000, rank=True).get("passives", [])
                index = {str(n["id"]): n for n in notables}
                index.update({str(n["name"]).lower(): n for n in notables if not n.get("ascendancy")})
                candidates = []
                for ref in nodes:
                    hit = index.get(str(ref).strip().lower())
                    if not hit:
                        raise ValueError(f"PoB's tree has no notable {ref}")
                    candidates.append(hit)
                candidates = list({n["id"]: n for n in candidates}.values())
            elif has_list:
                candidates = list(info.get("candidates") or [])
            else:
                found = bridge.request("look_passives", query=query, type="Notable", unallocated=True,
                                       ascendancy=False, limit=5000, rank=True)
                candidates = [n for n in found.get("passives", []) if str(n["name"]).lower() not in current]
        out: Dict[str, Any] = {"source": "Path of Building", "slot": slot,
                               "item": item.get("name"), "current_anoints": item.get("anoints") or [],
                               "tree": info.get("tree"), "anoint_list": has_list}
        if not has_list and not nodes:
            out["note"] = (f"PoB has no anoint list for passive tree {info.get('tree')} (its own Anoint button "
                           "offers none), so every unallocated notable was measured; check in game that a "
                           "pick can be anointed")
        if not candidates:
            return {"source": "Path of Building", "metric": metric, **out, "candidates": 0, "results": []}
        keys = objective.keys(fields or HEADLINE)
        trials = [{"name": n["name"], "anoint": {"node": n["id"], "slot": slot}} for n in candidates]
        answer = _rank_rows(_evaluate(trials, keys, config, verify=_verify_count(verify, limit),
                                      score=_changed_score(objective), max_trials=MAX_RANK_TRIALS,
                                      objective=objective), metric, objective)
        out = {**_head(metric, objective, answer), **out}
        base = answer["base"]
        by_name = {n["name"]: n for n in candidates}
        rows, failed = [], []
        for row in answer["rows"]:
            if not row.get("ok"):
                failed.append({"name": row["name"], "error": row.get("error")})
                continue
            if not row["change"]:
                continue
            node = by_name[row["name"]]
            entry: Dict[str, Any] = {"node": node["id"], "name": node["name"], "stats": node.get("stats")}
            if not objective.weighted:
                gain = _gain(row, metric)
                entry.update(gain=gain, gain_percent=_percent(gain, base[metric]))
            entry["changes"] = row["change"]
            if node.get("recipe"):
                entry["recipe"] = node["recipe"]
            rows.append(_with_verified(_judged(entry, row), row))
        rows.sort(key=_better_first("score" if objective.weighted else "gain"), reverse=True)
        out.update(base=base, candidates=len(trials), that_change_something=len(rows),
                   results=rows[:limit] if limit > 0 else rows)
        if failed:
            out["could_not_calculate"] = failed[:10]
        if "verification" in answer:
            out["verification"] = answer["verification"]
        return out
    return _safe(run)


def _worth_rows(answer: Dict[str, Any], metric: str, describe: Callable[[int, Dict[str, Any]], Dict[str, Any]],
                objective: Optional[Objective] = None) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Rows for the "what is it worth" tools: how much of `metric` the build loses without
    the thing (`worth`, positive when it helps; negative when removing it makes the build
    better), and the other stats that moved. Rows PoB could not calculate go to `failed`.
    With goals, `worth` is the weighted score lost; with limits, a thing whose removal
    breaks one is `needed_for_limits` (listing what breaks) and sorts first."""
    objective = objective or Objective.parse(metric)
    base = answer["base"]
    rows, failed = [], []
    for position, row in enumerate(answer["rows"]):
        entry = describe(position, row)
        if not row.get("ok"):
            failed.append({**entry, "error": row.get("error")})
            continue
        worth = -_row_value(row, objective) + 0.0  # no "-0.0"
        entry["worth"] = worth
        if not objective.weighted:
            entry["worth_percent"] = _percent(worth, base[metric])
        if row.get("breaks"):
            entry["needed_for_limits"] = True
            entry["removing_breaks"] = row["breaks"]
        entry["without"] = row["change"]
        if row.get("orphaned"):
            entry["also_removed"] = row["orphaned"]
        rows.append(_with_verified(entry, row))
    rows.sort(key=lambda r: (r.get("needed_for_limits", False), r["worth"]), reverse=True)
    return rows, failed


def _worth_answer(answer: Dict[str, Any], metric: str, head: Dict[str, Any], rows: List[Dict[str, Any]],
                  failed: List[Dict[str, Any]], limit: int, objective: Optional[Objective] = None) -> Dict[str, Any]:
    out = {**_head(metric, objective or Objective.parse(metric), answer), **head, "base": answer["base"],
           "measured": len(answer["rows"]), "results": rows[:limit] if limit > 0 else rows}
    if failed:
        out["could_not_calculate"] = failed[:10]
    if "verification" in answer:
        out["verification"] = answer["verification"]
    return out


def _worth_score(objective: Objective):
    """Verification order for the worth tools: the biggest loss first (limits do not matter)."""
    def score(i: int, stats: Dict[str, Any], base: Dict[str, Any]) -> Optional[float]:
        value = _objective_value(objective, stats, base, skip_broken=False)
        return None if value is None else -value
    return score


def _fix_verified_worth(rows: List[Dict[str, Any]], metric: str, objective: Optional[Objective] = None) -> None:
    """A re-checked row whose full numbers differ gets its worth from the full calculation."""
    weighted = objective is not None and objective.weighted
    for row in rows:
        verified = row.get("verified")
        if verified and "change" in verified:
            if weighted:
                if "score" in verified:
                    verified["worth"] = -verified.pop("score")
            else:
                verified["worth"] = -verified["change"].get(metric, {}).get("change", 0)
            if "meets_limits" in verified:
                verified["needed_for_limits"] = not verified.pop("meets_limits")
                if "breaks" in verified:
                    verified["removing_breaks"] = verified.pop("breaks")


@mcp.tool()
def rank_items(metric: str = "CombinedDPS", slots: Optional[List[str]] = None,
               fields: Optional[List[str]] = None, config: Optional[Dict[str, Any]] = None,
               limit: int = 0, verify: int = 5, goals: Optional[Dict[str, float]] = None,
               limits: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """What each equipped item is worth: the item in every slot (or in `slots`) is taken
    off on its own and PoB's numbers are compared with the build as it is now. `worth` is
    how much of `metric` the build loses without it (largest first; negative when the build
    is better off without the item), `worth_percent` the same against the current value, and
    `without` every reported stat that moves. Nothing is changed or saved.

    metric: a PoB stat ("CombinedDPS", "TotalEHP", "Life", ...). slots: e.g. ["Helmet",
    "Ring 1"] (default: every slot that holds an item, jewels and flasks included).
    fields / config: as evaluate_many. verify: the biggest N are re-checked with PoB's full
    calculation (see evaluate_many). Use rank_item_mods for what each mod on one item is worth.
    goals: as evaluate_many; `worth` is then the weighted score lost without the item.
    limits: as evaluate_many; an item whose removal would break one is `needed_for_limits`
    (with `removing_breaks`) and comes first.
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        build = Build.loads(_open_xml())
        wanted = None
        if slots:
            wanted = {str(s).strip().lower(): str(s).strip() for s in slots}
        found = []
        for slot, item_id in build.items.slots().items():
            if item_id in ("0", "", None) or (wanted is not None and slot.lower() not in wanted):
                continue
            item = build.items.get_item(slot)
            if item is not None:
                found.append((slot, _item_text(item.raw_text)))
        if wanted is not None:
            have = {slot.lower() for slot, _ in found}
            missing = [name for key, name in wanted.items() if key not in have]
            if missing:
                raise ValueError(f"no item in {', '.join(missing)}")
        if not found:
            return {"source": "Path of Building", "metric": metric, "measured": 0, "results": []}
        keys = objective.keys(fields or HEADLINE)
        trials = [{"name": slot, "remove_item": slot} for slot, _ in found]
        answer = _rank_rows(_evaluate(trials, keys, config, verify=_verify_count(verify, limit),
                                      score=_worth_score(objective), objective=objective), metric, objective)

        def describe(position: int, row: Dict[str, Any]) -> Dict[str, Any]:
            slot, raw = found[position]
            return {"slot": slot, "item": pob_item_title(raw) or None}
        rows, failed = _worth_rows(answer, metric, describe, objective)
        _fix_verified_worth(rows, metric, objective)
        return _worth_answer(answer, metric, {}, rows, failed, limit, objective)
    return _safe(run)


@mcp.tool()
def rank_item_mods(slot: str, metric: str = "CombinedDPS", fields: Optional[List[str]] = None,
                   config: Optional[Dict[str, Any]] = None, verify: int = 5,
                   goals: Optional[Dict[str, float]] = None,
                   limits: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Which mods on one item matter: each implicit and explicit line of the item in `slot`
    (e.g. "Helmet", "Ring 2") is left off on its own and PoB's numbers are compared with the
    build as it is now. `worth` is how much of `metric` the build loses without that line
    (largest first; a line that changes nothing shows 0, so expensive mods that do little
    stand out), `without` every reported stat that moves. Nothing is changed or saved.

    metric, fields, config, verify, goals and limits: as rank_items.
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        item = Build.loads(_open_xml()).items.get_item(slot)
        if item is None:
            raise ValueError(f"no item in {slot}")
        raw = _item_text(item.raw_text)
        lines = pob_item_mods(raw)
        if not lines:
            raise ValueError(f"the item in {slot} has no modifiers to measure")
        keys = objective.keys(fields or HEADLINE)
        trials, kept = [], []
        for kind, index, text in lines:
            trials.append({"name": text, "item": {"slot": slot, "text": pob_item_without(raw, index)}})
            kept.append((kind, text))
        answer = _rank_rows(_evaluate(trials, keys, config, verify=verify, score=_worth_score(objective),
                                      objective=objective), metric, objective)

        def describe(position: int, row: Dict[str, Any]) -> Dict[str, Any]:
            return {"mod": kept[position][1], "kind": kept[position][0]}
        rows, failed = _worth_rows(answer, metric, describe, objective)
        _fix_verified_worth(rows, metric, objective)
        return _worth_answer(answer, metric, {"slot": slot, "item": pob_item_title(raw) or None}, rows, failed, 0,
                             objective)
    return _safe(run)


@mcp.tool()
def rank_allocated(metric: str = "CombinedDPS", types: Optional[List[str]] = None,
                   fields: Optional[List[str]] = None, config: Optional[Dict[str, Any]] = None,
                   limit: int = 20, verify: int = 5, goals: Optional[Dict[str, float]] = None,
                   limits: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """What each allocated passive is worth, to find wasted points: every allocated
    passive (Notable, Keystone and Normal by default) is removed on its own, together with
    any passives that would lose their connection to the tree (`also_removed`), and PoB's
    numbers are compared with the build as it is now. `worth` is how much of `metric` the
    build loses without it, `without` every reported stat that moves. Results are sorted
    least valuable first, so the weakest points come first; a passive that is needed to
    reach others shows their loss too. Nothing is changed or saved.

    types: any of Notable, Keystone, Normal (default all three). metric, fields, config and
    verify: as rank_items (verify re-checks the least valuable N, the likely waste).
    goals: as rank_items. limits: a passive whose removal would break one (e.g. it holds
    your resistances at the cap) is `needed_for_limits` and goes last, so the passives
    first in the list are the ones you can take out without breaking anything.
    """
    def run() -> Dict[str, Any]:
        objective = Objective.parse(metric, goals, limits)
        known = {"notable": "Notable", "keystone": "Keystone", "normal": "Normal"}
        wanted = [t.strip().lower() for t in (types or list(known))]
        bad = [t for t in wanted if t not in known]
        if bad:
            raise ValueError(f"unknown passive type {', '.join(bad)}; use Notable, Keystone or Normal")
        kinds = {known[t] for t in wanted}
        with Bridge(timeout=60.0) as bridge:
            reply = bridge.request("look_passives", limit=5000, rank=True)
        nodes = [n for n in reply.get("passives", []) if n.get("allocated") and n.get("type") in kinds]
        if not nodes:
            return {"source": "Path of Building", "metric": metric, "measured": 0, "results": []}
        keys = objective.keys(fields or HEADLINE)
        trials = [{"name": str(n["name"]), "deallocate": [n["id"]]} for n in nodes]

        def score(i: int, stats: Dict[str, Any], base: Dict[str, Any]) -> Optional[float]:
            return _objective_value(objective, stats, base)
        answer = _rank_rows(_evaluate(trials, keys, config, verify=_verify_count(verify, limit), score=score,
                                      max_trials=MAX_RANK_TRIALS, objective=objective), metric, objective)

        def describe(position: int, row: Dict[str, Any]) -> Dict[str, Any]:
            node = nodes[position]
            return {"node": node["id"], "name": node["name"], "type": node["type"], "stats": node.get("stats")}
        rows, failed = _worth_rows(answer, metric, describe, objective)
        rows.sort(key=lambda r: (r.get("needed_for_limits", False), r["worth"]))
        _fix_verified_worth(rows, metric, objective)
        return _worth_answer(answer, metric, {"order": "least valuable first"}, rows, failed, limit, objective)
    return _safe(run)


#: most seconds optimize_tree searches by default (the full-calculation checks come after)
OPTIMIZE_SECONDS = 120


def _node_names(ids: List[int], names: Dict[int, str]) -> List[Dict[str, Any]]:
    return [{"id": n, "name": names.get(n)} for n in ids]


@mcp.tool()
def optimize_tree(metric: str = "CombinedDPS", goals: Optional[Dict[str, float]] = None,
                  limits: Optional[List[Dict[str, Any]]] = None, points: Optional[int] = None,
                  respec: int = 0, require: Optional[List[str]] = None, avoid: Optional[List[str]] = None,
                  keep: Optional[List[str]] = None, max_path_cost: int = 4, types: Optional[List[str]] = None,
                  candidates: int = 3, fields: Optional[List[str]] = None,
                  apply: int = 0, max_seconds: int = OPTIMIZE_SECONDS) -> Dict[str, Any]:
    """Find a better passive tree for the open build: spend points (and, with `respec`,
    move points) where PoB says they help most. Works on hidden copies; the open build is
    not changed and nothing is saved. Returns the best few trees, each with a change list
    ready for edit_build.

    How it searches: every passive reachable within `max_path_cost` points is measured
    with its whole path (PoB's fast calculator); the path with the best gain per point
    that keeps the limits is allocated in the hidden copy, and the search repeats until
    the points run out or nothing gains. With `respec`, it also tries swaps: take back an
    allocated passive (and any passive that would lose its connection) and spend the
    points elsewhere, while that gains. Each further candidate starts from a different
    first notable or keystone. Every finished tree is checked with PoB's full calculation
    of the build with the change list applied; a tree that comes out worse loses its last
    steps until it is not. The configuration is never changed.

    metric / goals / limits: what "better" means, as evaluate_many (goals replace metric;
      limits are kept by every step, e.g. [{"capped": "elemental"}]).
    points: how many more points the tree may use than now (default: the unspent points
      PoB counts; more than that plans ahead).
    respec: most allocated points the search may take back and spend elsewhere (0 = only
      spend points).
    require: passives (names or ids) the tree must have; their paths are allocated first
      and count against points. avoid: passives never to allocate (every passive of that
      name). keep: allocated passives a respec must not take back.
    max_path_cost: longest path measured in one step. types: passive types a step may
      aim for and a respec may take back (default Normal, Notable, Keystone).
    candidates: how many different trees to return (1 to 5). fields: stats to report
      (default the get_stats headline list). max_seconds: time for the search (10 to 600).

    Each candidate has `changes` (pass to edit_build as is: deallocate, allocate, and the
    attribute chosen for each Attribute passive), the points it uses, the steps in order,
    PoB's full numbers after the change (`stats`) and their `change` against `base`, and
    `score`/`gain`. Apply one with edit_build, then get_stats to confirm.

    apply: a result rank (1 = the best) to put into the open build right away, as
    edit_build would: not saved, one undo_edit step, and PoB's before/after under
    `applied`. Default 0: change nothing.
    """
    def run() -> Dict[str, Any]:
        import time

        from . import tree_opt

        objective = Objective.parse(metric, goals, limits)
        if not 1 <= candidates <= 5:
            raise ValueError("candidates is 1 to 5")
        if max_path_cost < 1 or max_path_cost > 10:
            raise ValueError("max_path_cost is 1 to 10")
        if respec < 0:
            raise ValueError("respec is 0 or more points")
        if not 0 <= apply <= candidates:
            raise ValueError("apply is 0 (change nothing) or a result rank up to candidates")
        if points is not None and points < 0:
            raise ValueError("points is 0 or more")
        if not 10 <= max_seconds <= 600:
            raise ValueError("max_seconds is 10 to 600")
        known = {"notable": "Notable", "keystone": "Keystone", "normal": "Normal"}
        wanted = [t.strip().lower() for t in (types or list(known))]
        bad = [t for t in wanted if t not in known]
        if bad:
            raise ValueError(f"unknown passive type {', '.join(bad)}; use Notable, Keystone or Normal")
        keys = objective.keys(fields or HEADLINE)
        started = time.monotonic()
        with Bridge(timeout=180.0) as bridge:
            xml = bridge.read()
            original_build = Build.loads(xml)
            chosen = list(original_build.tree.attribute_choices().values())
            default_attribute = max(("Strength", "Dexterity", "Intelligence"), key=chosen.count) if chosen else "Strength"
            settings = tree_opt.Settings(objective, 0, respec, max_path_cost, [known[t] for t in wanted],
                                         require=list(require or []), avoid=list(avoid or []), keep=list(keep or []),
                                         default_attribute=default_attribute,
                                         deadline=started + max_seconds)

            def open_session(source: str) -> WhatIf:
                return WhatIf(source, fields=keys, bridge=bridge)

            runs: List[tree_opt.Run] = []
            wi = open_session(xml)
            try:
                base = dict(wi.base)
                objective.check(base)
                tree = tree_opt.resolve(wi, settings)
                pts = tree.get("points") or wi.points or {}
                unspent = max(0, int(pts.get("normal_max", 0)) - int(pts.get("normal_used", 0)))
                settings.budget = unspent if points is None else int(points)
                original = [int(a["id"]) for a in tree.get("allocated") or []]
                names = {int(a["id"]): a.get("name") for a in tree.get("allocated") or []}
                if settings.budget == 0 and respec == 0 and not require:
                    raise ValueError("the build has no unspent passive points; give points (to plan ahead) "
                                     "or respec (to move points)")
                first = tree_opt.Run(wi, settings, base, open_session).run()
                wi = first.wi
                runs.append(first)
            finally:
                wi.close()
            while len(runs) < candidates and not settings.out_of_time():
                seed = tree_opt.next_seed(first, runs)
                if seed is None:
                    break
                wi = open_session(xml)
                try:
                    current = tree_opt.Run(wi, settings, base, open_session).run(seed, start=first)
                    wi = current.wi
                finally:
                    wi.close()
                runs.append(current)
            searched = round(time.monotonic() - started, 1)

            full_base = _pick(calculate(xml, groups=False, bridge=bridge).output, keys)

            def full_calc(changes: List[Dict[str, Any]]) -> Dict[str, Any]:
                build = Build.loads(xml)
                _apply_changes(build, changes)
                return _pick(calculate(build.serialize(), groups=False, bridge=bridge).output, keys)
            checked = tree_opt.verify_runs(runs, original, objective, full_base, full_calc)
        for found in runs:
            for step in found.steps:
                names.setdefault(step["node"], step.get("name"))
                for n, name in zip(step["deallocate"], step.get("deallocate_names") or []):
                    names.setdefault(n, name)
        results = []
        for entry in checked:
            if entry["breaks"] or entry["score"] <= tree_opt.EPS:
                continue
            stats, change = entry["stats"], entry["change"]
            row: Dict[str, Any] = {"rank": len(results) + 1, "points": change["points"],
                                   "changes": change["changes"]}
            if objective.weighted:
                row["score"] = round(entry["score"], 4)
            else:
                gain = stats.get(metric, 0) - full_base.get(metric, 0)
                row["gain"] = gain
                row["gain_percent"] = _percent(gain, full_base.get(metric, 0))
            if objective.limits:
                row["meets_limits"] = True
            row["change"] = {k: {"before": full_base[k], "after": v, "change": v - full_base[k]}
                             for k, v in stats.items() if k in full_base and not _same(v, full_base[k])}
            row["stats"] = stats
            row["steps"] = [{"take": s["name"], "type": s["type"], "points": s["points"],
                             **({"required": True} if s["kind"] == "require" else {}),
                             **({"give_up": [n for n in s["deallocate_names"] if n]} if s["deallocate"] else {})}
                            for s in entry["steps"]]
            if change["deallocate"]:
                row["taken_back"] = _node_names(change["deallocate"], names)
            if entry["dropped_steps"]:
                row["dropped_steps"] = entry["dropped_steps"]
                row["note"] = (f"PoB's full calculation found the whole tree worse, so its last "
                               f"{entry['dropped_steps']} step(s) were dropped")
            results.append(row)
            if len(results) >= candidates:
                break
        answer: Dict[str, Any] = _head(metric, objective, {"objective": objective.summary(base)}
                                       if objective.active else {})
        answer.update({
            "base": full_base,
            "points": {"available": settings.budget, "unspent_now": unspent, "respec": respec},
            "searched_seconds": searched, "trials": sum(r.trials for r in runs),
            "results": results,
        })
        if any(r.stopped_early for r in runs):
            answer["stopped_early"] = (f"the search used its {max_seconds} s before it finished; raise "
                                       "max_seconds for a fuller search")
        if not results:
            answer["note"] = ("PoB found no passive change that helps within these points and limits"
                              if not checked else
                              "PoB's full calculation found none of the trees better than the build as it is")
        _apply_winner(answer, apply)
        return answer
    return _safe(run)


#: item slots optimize_build tries uniques in, and the unique item type each takes
BUILD_SLOTS = {"Helmet": "Helmet", "Body Armour": "Body Armour", "Gloves": "Gloves", "Boots": "Boots",
               "Belt": "Belt", "Amulet": "Amulet", "Ring 1": "Ring", "Ring 2": "Ring"}
#: slots optimize_build wears spares in and crafts on (uniques use BUILD_SLOTS only)
ITEM_SLOTS = (*BUILD_SLOTS, "Weapon 1", "Weapon 2")
BUILD_PARTS = ("passives", "gems", "uniques", "anoints", "spares", "crafts")
#: most seconds optimize_build searches by default (the full-calculation checks come after)
OPTIMIZE_BUILD_SECONDS = 180
#: attribute and Spirit limits optimize_build keeps unless keep_requirements is false
_REQUIREMENT_LIMITS = (("Str", "ReqStr", "Strength meets gem and item requirements"),
                       ("Dex", "ReqDex", "Dexterity meets gem and item requirements"),
                       ("Int", "ReqInt", "Intelligence meets gem and item requirements"))


#: stats the automatic limits read
_AUTO_LIMIT_STATS = ["Str", "Dex", "Int", "ReqStr", "ReqDex", "ReqInt", "SpiritUnreserved",
                     "MissingFireResist", "MissingColdResist", "MissingLightningResist", "TotalEHP"]
#: most TotalEHP may drop with protect_defences
PROTECT_EHP_DROP_PERCENT = 10


def _auto_limits(base: Dict[str, Any], requirements: bool, defences: bool) -> List[Any]:
    """optimize_build's own limits, for the stats PoB reports for this build."""
    from .objective import Limit

    def has(*stats: str) -> bool:
        return all(isinstance(base.get(s), (int, float)) for s in stats)
    out = []
    if requirements:
        out += [Limit(stat, "at_least", req, name) for stat, req, name in _REQUIREMENT_LIMITS if has(stat, req)]
        if has("SpiritUnreserved"):
            out.append(Limit("SpiritUnreserved", "at_least", 0, "Spirit not over-reserved"))
    if defences:
        out += [Limit(f"Missing{e}Resist", "at_most", 0, f"{e} resistance capped")
                for e in ("Fire", "Cold", "Lightning") if has(f"Missing{e}Resist")]
        if has("TotalEHP"):
            out.append(Limit("TotalEHP", "max_drop_percent", PROTECT_EHP_DROP_PERCENT))
    return out


def _build_step(step: Dict[str, Any]) -> Dict[str, Any]:
    """One step of an optimize_build result in plain terms."""
    part = step.get("part")
    if part == "gem":
        return {"part": "gem", "group": step["group"], "slot": step["slot"], "replace": step.get("old"),
                "with": step["new"]}
    if part == "item":
        out = {"part": step["kind"], "slot": step["slot"], "item": step.get("item")}
        if step.get("old_item"):
            out["replaces"] = step["old_item"]
        if step.get("notable"):
            out["notable"] = step["notable"]
        if step.get("mod"):
            out["mod"] = step["mod"]
            if step.get("affix"):
                out["affix"] = step["affix"]
        if step.get("item_id"):
            out["item_id"] = step["item_id"]
        return out
    out = {"part": "passive", "take": step.get("name"), "type": step.get("type"), "points": step.get("points")}
    if step.get("kind") == "require":
        out["required"] = True
    if step.get("deallocate"):
        out["give_up"] = [n for n in step.get("deallocate_names") or [] if n]
    return out


def _left_out(what: Tuple[Any, ...]) -> str:
    """A support, unique or anoint a candidate was searched without, in words."""
    if what[0] == "gem":
        return f"support {what[1]}"
    if what[0] == "unique":
        return f"unique {what[2]} ({what[1]})"
    if what[0] == "spare":
        return f"stored item {what[1]}"
    if what[0] == "craft":
        return f"crafted mod group {what[2]} on {what[1]}"
    return f"anoint {what[2]}" if what[0] == "anoint" else str(what)


@mcp.tool()
def optimize_build(metric: str = "CombinedDPS", goals: Optional[Dict[str, float]] = None,
                   limits: Optional[List[Dict[str, Any]]] = None, parts: Optional[List[str]] = None,
                   points: Optional[int] = None, respec: int = 0, require: Optional[List[str]] = None,
                   avoid: Optional[List[str]] = None, keep: Optional[List[str]] = None, max_path_cost: int = 4,
                   types: Optional[List[str]] = None, groups: Optional[List[int]] = None,
                   slots: Optional[List[str]] = None, keep_requirements: bool = True,
                   protect_defences: bool = True, exclude: Optional[List[str]] = None, candidates: int = 3,
                   fields: Optional[List[str]] = None, apply: int = 0, craft_roll: Optional[float] = None,
                   max_seconds: int = OPTIMIZE_BUILD_SECONDS) -> Dict[str, Any]:
    """Improve the open build's passives, support gems and items together, one swap at a
    time, where PoB says it helps most. Works on hidden copies; the open build is not
    changed and nothing is saved. Returns the best few builds, each with one change list
    ready for edit_build.

    Moves it tries (`parts`, default all six):
      passives  spend unspent points (and, with `respec`, move points), as optimize_tree
      gems      replace one support gem in a socket group with another support; groups
                keep their size, and a support the build already uses is not offered again
      uniques   put a unique item PoB knows in an item slot (helmet, body armour, gloves,
                boots, belt, amulet, rings; uniques above the character's level are skipped)
      anoints   anoint the amulet with a notable PoB's Anoint button offers
      spares    wear an item the build stores but does not wear, in each slot PoB lets it
                go (the eight above and Weapon 1 / Weapon 2; items above the character's
                level are skipped). The change is an `equip` by item id, so the item it
                replaces stays stored
      crafts    add one mod to a worn magic or rare item that is not corrupted: each mod
                group PoB's affix list allows on that base, at the best tier the item level
                and character level allow, the item's existing stats left out. One craft
                per item. When PoB tracks the item's prefixes and suffixes only open ones
                are filled; otherwise PoB cannot tell them apart, so the step says
                `check_open_affix` and you should check the item has room in game
    First every candidate is measured once against the build as it is (each support added
    to each group, each unique in each slot, each anoint, each spare, each craft), and the
    best few of each are kept. Then the search alternates: the gem or item swap with the largest gain that keeps
    the limits is made, one at a time, until none gains; then the passive tree search
    spends the points; then gems and items again. Each further candidate does without the
    biggest swap of every earlier one (listed in `without`), so it is a real alternative. Every finished build is checked with PoB's full calculation of the build with
    its change list applied; one that comes out worse loses its last steps until it is not.
    The configuration is never changed.

    metric / goals / limits: what "better" means, as evaluate_many.
    keep_requirements: also keep Strength, Dexterity and Intelligence at what the gems and
      items need, and Spirit not over-reserved. Default true.
    protect_defences: also keep elemental resistances capped and TotalEHP from dropping
      more than 10%, so a damage search does not trade away the build's defences. Default
      true; set false to search on `limits` alone.
    (A limit the build already breaks, such as a resistance below its cap now, only may
    not get worse.)
    points, respec, require, avoid, keep, max_path_cost, types: the passive search, as
      optimize_tree (points default to the unspent ones; with none and respec 0 the tree is
      left alone).
    groups: socket groups (1-based, as get_build lists them) whose supports may change
      (default every enabled group with supports). slots: item slots for uniques (default
      the eight above; spares and crafts also Weapon 1 and Weapon 2). exclude: support gems
      and uniques never to suggest, by name (e.g.
      lineage supports or uniques you cannot get).
    craft_roll: where in its range a crafted mod rolls, 0 (lowest) to 1 (highest); default
      PoB's own default affix quality setting.
    candidates: how many different builds to return (1 to 5). fields: stats to report
      (default the get_stats headline list). max_seconds: time for the search (20 to 900).

    Each candidate has `changes` (pass to edit_build as is: deallocate, allocate,
    attributes, replace_gem, item and equip changes), `points`, `gain`/`gain_percent` (or
    `score`), `change` against `base` (PoB's full numbers), `stats`, and `steps` in the
    order taken. Apply one with edit_build, then get_stats to confirm; undo_edit puts it back.

    apply: a result rank (1 = the best) to put into the open build right away, as
    edit_build would: not saved, one undo_edit step, and PoB's before/after under
    `applied`. Default 0: change nothing.
    """
    def run() -> Dict[str, Any]:
        import time

        from . import build_opt, tree_opt

        objective = Objective.parse(metric, goals, limits)
        wanted_parts = [str(p).strip().lower() for p in (parts or BUILD_PARTS)]
        bad = [p for p in wanted_parts if p not in BUILD_PARTS]
        if bad or not wanted_parts:
            raise ValueError(f"parts are any of {', '.join(BUILD_PARTS)}" + (f" (not {', '.join(bad)})" if bad else ""))
        if not 1 <= candidates <= 5:
            raise ValueError("candidates is 1 to 5")
        if max_path_cost < 1 or max_path_cost > 10:
            raise ValueError("max_path_cost is 1 to 10")
        if respec < 0:
            raise ValueError("respec is 0 or more points")
        if not 0 <= apply <= candidates:
            raise ValueError("apply is 0 (change nothing) or a result rank up to candidates")
        if points is not None and points < 0:
            raise ValueError("points is 0 or more")
        if not 20 <= max_seconds <= 900:
            raise ValueError("max_seconds is 20 to 900")
        known = {"notable": "Notable", "keystone": "Keystone", "normal": "Normal"}
        wanted_types = [t.strip().lower() for t in (types or list(known))]
        bad = [t for t in wanted_types if t not in known]
        if bad:
            raise ValueError(f"unknown passive type {', '.join(bad)}; use Notable, Keystone or Normal")
        if craft_roll is not None and not 0 <= craft_roll <= 1:
            raise ValueError("craft_roll is 0 (lowest roll) to 1 (highest roll)")
        slot_names = {s.lower(): s for s in ITEM_SLOTS}
        item_slots = []
        for s in (slots or list(ITEM_SLOTS)):
            name = slot_names.get(str(s).strip().lower())
            if not name:
                raise ValueError(f"slot {s} is not one of {', '.join(ITEM_SLOTS)}")
            item_slots.append(name)
        chosen_slots = [s for s in item_slots if s in BUILD_SLOTS]
        excluded = {str(name).strip().lower() for name in exclude or [] if str(name).strip()}
        keys = objective.keys(fields or HEADLINE)
        if keep_requirements or protect_defences:
            keys = list(dict.fromkeys(keys + _AUTO_LIMIT_STATS))
        started = time.monotonic()
        notes: List[str] = []
        with Bridge(timeout=180.0) as bridge:
            xml = bridge.read()
            original_build = Build.loads(xml)
            level = original_build.meta.level
            chosen = list(original_build.tree.attribute_choices().values())
            default_attribute = max(("Strength", "Dexterity", "Intelligence"), key=chosen.count) if chosen else "Strength"

            supports: List[Dict[str, Any]] = []
            if "gems" in wanted_parts:
                reply = bridge.request("look_gems", support=True, limit=5000, rank=True)
                for gem in reply.get("gems", []):
                    if str(gem["name"]).lower() in excluded:
                        continue
                    try:
                        supports.append({"name": gem["name"], "gem_id": resolve_gem(bridge, gem["name"])["gem_id"]})
                    except (PoB2Error, KeyError, ValueError):
                        continue
                supports = list({s["gem_id"]: s for s in supports}.values())
            uniques: Dict[str, List[Dict[str, Any]]] = {}
            if "uniques" in wanted_parts:
                by_type: Dict[str, List[Dict[str, Any]]] = {}
                for slot in chosen_slots:
                    kind = BUILD_SLOTS[slot]
                    if kind not in by_type:
                        found = bridge.request("look_uniques", slot=kind, full=True, in_mods=False,
                                               limit=5000, rank=True).get("uniques", [])
                        by_type[kind] = [u for u in found if u.get("type") == kind and u.get("text")
                                         and (u.get("level") or 0) <= level
                                         and str(u.get("name")).lower() not in excluded]
                    equipped = original_build.items.get_item(slot)
                    title = pob_item_title(_item_text(equipped.raw_text)) if equipped is not None else ""
                    uniques[slot] = [{"name": u["name"], "text": u["text"]} for u in by_type[kind]
                                     if not title.startswith(str(u["name"]))]
            anoints: List[Dict[str, Any]] = []
            if "anoints" in wanted_parts:
                info = bridge.request("look_anoints", slot="Amulet")
                item = info.get("item")
                if not item or not item.get("anointable"):
                    notes.append("anoints skipped: there is no amulet that can be anointed")
                elif not info.get("has_list"):
                    notes.append(f"anoints skipped: PoB has no anoint list for passive tree {info.get('tree')}")
                else:
                    anoints = [{"id": c["id"], "name": c["name"]} for c in info.get("candidates") or []]
            spares: List[Dict[str, Any]] = []
            if "spares" in wanted_parts:
                found = bridge.request("look_spares", slots=item_slots, level=level)
                spares = [s for s in found.get("spares") or [] if str(s.get("name")).split(",")[0].lower() not in excluded]
                if found.get("too_high"):
                    notes.append("stored items above the character's level were skipped: "
                                 + ", ".join(f"{s['name']} (level {s['level']})" for s in found["too_high"][:8]))
            crafts: Dict[str, List[Dict[str, Any]]] = {}
            craft_info: Dict[str, Dict[str, Any]] = {}
            if "crafts" in wanted_parts:
                skipped: Dict[str, List[str]] = {}
                for slot in item_slots:
                    info = bridge.request("look_crafts", slot=slot, level=level, roll=craft_roll)
                    if info.get("crafts"):
                        crafts[slot] = info["crafts"]
                        craft_info[slot] = info
                    elif info.get("skipped") and "there is no item" not in info["skipped"]:
                        skipped.setdefault(info["skipped"], []).append(slot)
                for reason, where in skipped.items():
                    notes.append(f"no crafts on {', '.join(where)}: {reason}")
            catalog = build_opt.Catalog(supports, uniques, anoints, spares=spares, crafts=crafts)

            tree_settings = tree_opt.Settings(objective, 0, respec, max_path_cost,
                                              [known[t] for t in wanted_types], require=list(require or []),
                                              avoid=list(avoid or []), keep=list(keep or []),
                                              default_attribute=default_attribute)

            def open_session(source: str) -> WhatIf:
                return WhatIf(source, fields=keys, bridge=bridge)

            runs: List[build_opt.Run] = []
            wi = open_session(xml)
            try:
                base = dict(wi.base)
                objective.limits += _auto_limits(base, keep_requirements, protect_defences)
                objective.check(base)
                tree = tree_opt.resolve(wi, tree_settings)
                pts = tree.get("points") or wi.points or {}
                unspent = max(0, int(pts.get("normal_max", 0)) - int(pts.get("normal_used", 0)))
                tree_settings.budget = unspent if points is None else int(points)
                original = [int(a["id"]) for a in tree.get("allocated") or []]
                names = {int(a["id"]): a.get("name") for a in tree.get("allocated") or []}
                use_passives = "passives" in wanted_parts and bool(tree_settings.budget or respec or require)
                if "passives" in wanted_parts and not use_passives:
                    notes.append("passives left alone: the build has no unspent points (give points or respec)")
                settings = build_opt.Settings(objective, tree_settings, passives=use_passives,
                                              gem_groups=groups, gems="gems" in wanted_parts,
                                              deadline=started + max_seconds)
                if not (use_passives or supports or catalog.uniques or anoints or spares or crafts):
                    raise ValueError("nothing to try: " + "; ".join(notes or ["no parts chosen"]))
                catalog.prepare(wi, objective, base, settings)
                if candidates > 1:  # the first run gets the larger share; later ones split the rest
                    settings.deadline = started + max_seconds * (0.6 if candidates == 2 else 0.5)
                first = build_opt.Run(wi, settings, base, catalog, open_session).run()
                wi = first.wi
                runs.append(first)
            finally:
                wi.close()
            while len(runs) < candidates and time.monotonic() < started + max_seconds:
                banned = build_opt.banned_after(runs)
                if banned is None:
                    break
                left = started + max_seconds - time.monotonic()
                settings.deadline = time.monotonic() + left / (candidates - len(runs))
                wi = open_session(xml)
                try:
                    current = build_opt.Run(wi, settings, base, catalog, open_session).run(banned)
                    wi = current.wi
                finally:
                    wi.close()
                runs.append(current)
            searched = round(time.monotonic() - started, 1)

            full_base = _pick(calculate(xml, groups=False, bridge=bridge).output, keys)

            def full_calc(changes: List[Dict[str, Any]]) -> Dict[str, Any]:
                build = Build.loads(xml)
                _apply_changes(build, changes, bridge)
                return _pick(calculate(build.serialize(), groups=False, bridge=bridge).output, keys)
            checked = build_opt.verify_runs(runs, original, objective, full_base, full_calc)
        for found in runs:
            for step in found.steps:
                if step.get("part") == "passive":
                    names.setdefault(step["node"], step.get("name"))
                    for n, name in zip(step["deallocate"], step.get("deallocate_names") or []):
                        names.setdefault(n, name)
        results = []
        for entry in checked:
            if entry["breaks"] or entry["score"] <= build_opt.EPS:
                continue
            stats, change = entry["stats"], entry["change"]
            row: Dict[str, Any] = {"rank": len(results) + 1, "points": change["points"],
                                   "changes": change["changes"]}
            if objective.weighted:
                row["score"] = round(entry["score"], 4)
            else:
                gain = stats.get(metric, 0) - full_base.get(metric, 0)
                row["gain"] = gain
                row["gain_percent"] = _percent(gain, full_base.get(metric, 0))
            if objective.limits:
                row["meets_limits"] = True
            row["change"] = {k: {"before": full_base[k], "after": v, "change": v - full_base[k]}
                             for k, v in stats.items() if k in full_base and not _same(v, full_base[k])}
            row["stats"] = stats
            row["steps"] = [_build_step(s) for s in entry["steps"]]
            for step in row["steps"]:
                if step["part"] == "craft" and not craft_info.get(step["slot"], {}).get("affixes_known", True):
                    step["check_open_affix"] = (f"PoB does not know which mods on this item are prefixes or "
                                                f"suffixes: check it has an open {str(step.get('affix') or 'affix').lower()}")
            if entry["run"].banned:
                row["without"] = [_left_out(w) for w in sorted(entry["run"].banned, key=str)]
            if change["deallocate"]:
                row["taken_back"] = _node_names(change["deallocate"], names)
            if entry["dropped_steps"]:
                row["dropped_steps"] = entry["dropped_steps"]
                row["note"] = (f"PoB's full calculation found the whole build worse, so its last "
                               f"{entry['dropped_steps']} step(s) were dropped")
            results.append(row)
            if len(results) >= candidates:
                break
        answer: Dict[str, Any] = _head(metric, objective, {"objective": objective.summary(base)}
                                       if objective.active else {})
        answer.update({
            "base": full_base,
            "parts": wanted_parts,
            "measured": {**catalog.measured, "trials": catalog.trials + sum(r.trials for r in runs)},
            "points": {"available": tree_settings.budget, "unspent_now": unspent, "respec": respec},
            **({"craft_roll": next(iter(craft_info.values())).get("roll")} if craft_info else {}),
            "searched_seconds": searched,
            "results": results,
        })
        if notes:
            answer["notes"] = notes
        if any(r.stopped_early for r in runs):
            answer["stopped_early"] = (f"the search used its {max_seconds} s before it finished; raise "
                                       "max_seconds for a fuller search")
        if not results:
            answer["note"] = ("PoB found no change that helps within these parts and limits" if not checked else
                              "PoB's full calculation found none of the builds better than the build as it is")
        _apply_winner(answer, apply)
        return answer
    return _safe(run)


# ---------------------------------------------------------------------------
# solving for a goal: how much of a modifier, and fixing gaps
# ---------------------------------------------------------------------------

#: amounts the first round of a search tries; later rounds narrow between the two that
#: bracket the answer (each round is one bridge request)
_SOLVE_GRID = (1, 2, 3, 5, 8, 12, 20, 30, 50, 80, 120, 200, 300, 500, 800, 1200, 2000, 3000, 5000, 8000)
#: amounts tried per narrowing round
_SOLVE_ROUND = 9
#: most extra full-calculation checks spent when the full and fast calculations disagree
#: about an answer (each about 0.5 s)
_SOLVE_FULL_BUDGET = 10
MAX_SOLVE_AMOUNT = 100000

Meets = Callable[[Dict[str, Any]], bool]


def _modifier_template(modifier: str) -> str:
    text = (modifier or "").strip()
    if text.count("#") != 1:
        raise ValueError('modifier needs exactly one "#" where the amount goes, e.g. "+#% to Fire Resistance", '
                         '"+# to maximum Life" or "#% increased Spell Damage"')
    return text


def _mod_line(template: str, amount: int) -> str:
    return template.replace("#", str(amount))


def _search_amount(wi: WhatIf, template: str, meets: Meets, max_amount: int) -> Dict[str, Any]:
    """Smallest whole amount from 1 to `max_amount` at which `meets` holds by PoB's fast
    calculator: a coarse round over _SOLVE_GRID, then rounds that narrow between the last
    amount that falls short and the first that is enough. `seen` has PoB's numbers for every
    amount tried; `non_monotone` lists tried amounts above the answer that fall short again."""
    seen: Dict[int, Dict[str, Any]] = {}

    def probe(amounts: List[int]) -> None:
        todo = [a for a in dict.fromkeys(amounts) if a not in seen]
        if not todo:
            return
        rows = wi.eval([{"mods": [_mod_line(template, a)]} for a in todo])
        for a, row in zip(todo, rows):
            if not row.get("ok"):
                raise ValueError(f'PoB could not calculate the build with "{_mod_line(template, a)}": '
                                 f'{row.get("error", "no reason given")}')
            seen[a] = row.get("out") or {}

    grid = [a for a in _SOLVE_GRID if a < max_amount] + [max_amount]
    probe(grid)
    hi = next((a for a in grid if meets(seen[a])), None)
    if hi is None:
        return {"amount": None, "seen": seen, "non_monotone": []}
    lo = max((a for a in grid if a < hi), default=0)
    while hi - lo > 1:
        step = (hi - lo) / (_SOLVE_ROUND + 1)
        inner = sorted(a for a in {lo + max(1, round(step * k)) for k in range(1, _SOLVE_ROUND + 1)} if lo < a < hi)
        probe(inner)
        first = next((a for a in inner if meets(seen[a])), hi)
        lo = max((a for a in inner if a < first), default=lo)
        hi = first
    if hi > 1:
        probe([hi - 1])
    return {"amount": hi, "seen": seen,
            "non_monotone": sorted(a for a, stats in seen.items() if a > hi and not meets(stats))}


def _confirm_amount(wi: WhatIf, template: str, meets: Meets, amount: int, max_amount: int) -> Dict[str, Any]:
    """Re-check a search answer with PoB's full calculation (amount and amount - 1). When
    the full calculation disagrees, search near it with the full calculation, at most
    _SOLVE_FULL_BUDGET more checks. Returns the full calculation's answer."""
    full: Dict[int, Dict[str, Any]] = {}

    def check(amounts: List[int]) -> None:
        todo = [a for a in dict.fromkeys(amounts) if a > 0 and a not in full]
        full_base, rows = wi.check([{"mods": [_mod_line(template, a)]} for a in todo])
        full[0] = full_base
        for a, row in zip(todo, rows):
            if not row.get("ok"):
                raise ValueError(f'PoB\'s full calculation failed with "{_mod_line(template, a)}": '
                                 f'{row.get("error", "no reason given")}')
            full[a] = row.get("out") or {}

    check([amount, amount - 1])
    agrees = meets(full[amount]) and not meets(full[amount - 1])
    lo: Optional[int] = None
    hi: Optional[int] = None
    budget = _SOLVE_FULL_BUDGET
    if agrees:
        lo, hi = amount - 1, amount
    elif meets(full[0]):
        lo, hi = None, 0
    elif not meets(full[amount]):
        lo, step = amount, max(1, amount)
        while budget and hi is None and lo < max_amount:
            a = min(max_amount, lo + step)
            check([a])
            budget -= 1
            if meets(full[a]):
                hi = a
            else:
                lo, step = a, step * 2
    else:
        hi, lo = amount - 1, None
        while budget and lo is None:
            a = hi // 2
            if a > 0:
                check([a])
                budget -= 1
            if meets(full[a]):
                hi = a
            else:
                lo = a
    while budget and lo is not None and hi is not None and hi - lo > 1:
        a = (lo + hi) // 2
        check([a])
        budget -= 1
        if meets(full[a]):
            hi = a
        else:
            lo = a
    out: Dict[str, Any] = {"matches": agrees}
    if hi is None:
        out["amount"] = None
        out["note"] = (f'PoB\'s full calculation does not reach the goal at {_mod_line(template, amount)} '
                       f'(the fast one does), nor up to {_mod_line(template, lo or amount)}')
        return out
    out["amount"] = hi
    if not agrees:
        out["stats"] = full[hi]
        exact = lo is not None and hi - lo == 1
        out["note"] = ("PoB's full and fast calculations disagree here; the full calculation's amount is "
                       + ("the answer" if exact or hi == 0 else "enough, but a smaller one may be too")
                       + " (trust the full numbers)")
    return out


def _solve(wi: WhatIf, template: str, meets: Meets, max_amount: int, verify: bool) -> Dict[str, Any]:
    """The smallest amount of the modifier that meets the goal, PoB's numbers there and just
    below, and (with verify) the full calculation's check of it."""
    found = _search_amount(wi, template, meets, max_amount)
    amount = found["amount"]
    out: Dict[str, Any] = {"probes": len(found["seen"])}
    if amount is None:
        out.update(reachable=False, line=_mod_line(template, max_amount), at_max=found["seen"][max_amount])
        return out
    out.update(reachable=True, amount=amount, line=_mod_line(template, amount), stats=found["seen"][amount])
    if amount > 1:
        out["one_less"] = {"line": _mod_line(template, amount - 1), "stats": found["seen"][amount - 1]}
    if found["non_monotone"]:
        out["note"] = ("the goal is not met again at some larger amounts ("
                       + ", ".join(str(a) for a in found["non_monotone"][:5])
                       + "), so PoB's numbers do not rise steadily with this modifier")
    if verify:
        checked = _confirm_amount(wi, template, meets, amount, max_amount)
        out["verified"] = checked
        if not checked["matches"]:
            out["fast_amount"] = amount
            if checked.get("amount") is not None:
                out.update(amount=checked["amount"], line=_mod_line(template, checked["amount"]),
                           stats=checked.get("stats", out["stats"]))
                out.pop("one_less", None)
    return out


def _gap_solve(solved: Dict[str, Any], keep: List[str], base: Dict[str, Any]) -> Dict[str, Any]:
    """A _solve answer cut down for fix_gaps: the gap's own stats, plus the headline stats
    the modifier moves (`other_changes`)."""
    def cut(stats: Dict[str, Any]) -> Dict[str, Any]:
        return {k: stats[k] for k in keep if k in stats}
    out = dict(solved)
    if "stats" in out:
        stats = out["stats"]
        out["other_changes"] = {k: {"after": v, "change": v - base[k]} for k, v in stats.items()
                                if k in HEADLINE and k in base and v != base[k] and k not in keep}
        out["stats"] = cut(stats)
    if "one_less" in out:
        out["one_less"] = {"line": out["one_less"]["line"], "stats": cut(out["one_less"]["stats"])}
    if "at_max" in out:
        out["at_max"] = cut(out["at_max"])
    if "stats" in out.get("verified", {}):
        out["verified"] = {**out["verified"], "stats": cut(out["verified"]["stats"])}
    return out


def _goal(metric: str, target: Union[float, int, str], at_most: bool) -> Meets:
    def meets(stats: Dict[str, Any]) -> bool:
        value = stats.get(metric)
        bound = stats.get(target) if isinstance(target, str) else target
        if not isinstance(value, (int, float)) or not isinstance(bound, (int, float)):
            return False
        return value <= bound if at_most else value >= bound
    return meets


@mcp.tool()
def solve_for(metric: str, target: Union[float, str], modifier: str, at_most: bool = False,
              max_amount: int = 10000, fields: Optional[List[str]] = None,
              config: Optional[Dict[str, Any]] = None, verify: bool = True) -> Dict[str, Any]:
    """How much of a modifier the open build needs to reach a goal: the smallest whole
    amount of `modifier` at which PoB's `metric` reaches `target`. The modifier is added
    like a line in PoB's Configuration tab "Custom Modifiers", on a hidden copy of the
    build; the open build is not changed and nothing is saved.

    metric: a PoB stat ("CombinedDPS", "TotalEHP", "Life", "FireResist", ...).
    target: a number, or another PoB stat name to compare with at the same amount (e.g.
    metric "Str", target "ReqStr": enough Strength for the build's requirements).
    modifier: a modifier line with "#" where the amount goes, as PoB reads item and custom
    modifiers: "+#% to Fire Resistance", "+# to maximum Life", "#% increased Spell Damage",
    "+#% to all Elemental Resistances". PoB must understand the line, or the reason is given.
    at_most: the goal is metric at most target (e.g. "ManaCost"), instead of at least.
    max_amount: the largest amount tried (default 10000). fields / config: as evaluate_many.
    verify: the answer (and one less) is re-checked with PoB's full calculation, and when
    the two calculations disagree the full one decides (`fast_amount` then shows the other).

    Returns `amount` and `line` (the modifier with the amount filled in), PoB's numbers at
    that amount (`stats`) and at one less (`one_less`), and `base`. `already_met` when no
    modifier is needed; `reachable: false` with PoB's numbers at `max_amount` when even
    that is not enough. Amounts are whole numbers; a goal PoB's numbers do not reach
    steadily (they fall again at a larger amount) is noted.
    """
    def run() -> Dict[str, Any]:
        template = _modifier_template(modifier)
        if not 1 <= max_amount <= MAX_SOLVE_AMOUNT:
            raise ValueError(f"max_amount is 1 to {MAX_SOLVE_AMOUNT}")
        keys = list(dict.fromkeys([metric] + ([target] if isinstance(target, str) else [])
                                  + list(fields or HEADLINE)))
        meets = _goal(metric, target, at_most)
        settings = _config_settings(config)
        with Bridge(timeout=120.0) as bridge:
            with WhatIf(bridge.read(), fields=keys, bridge=bridge, config=settings or None) as wi:
                base = dict(wi.base)
                if metric not in base:
                    raise ValueError(f"PoB has no stat {metric} for this build; try CombinedDPS, TotalEHP, Life "
                                     "or FireResist")
                if isinstance(target, str) and target not in base:
                    raise ValueError(f"PoB has no stat {target} for this build to compare with")
                answer: Dict[str, Any] = {
                    "source": "Path of Building", "metric": metric, "target": target,
                    "goal": f"{metric} {'at most' if at_most else 'at least'} {target}",
                    "modifier": template, "base": base}
                if meets(base):
                    answer.update(already_met=True, amount=0,
                                  note=f"PoB already shows {metric} {base[metric]}; no modifier is needed")
                    return answer
                started = datetime.now()
                solved = _solve(wi, template, meets, max_amount, verify)
        answer.update(already_met=False, **solved)
        answer["seconds"] = round((datetime.now() - started).total_seconds(), 1)
        if solved.get("reachable"):
            answer["change"] = {k: {"after": v, "change": v - base[k]} for k, v in solved["stats"].items()
                                if k in base and v != base[k]}
        else:
            answer["note"] = (f'even "{solved["line"]}" does not get {metric} to {target}: PoB shows '
                              f'{solved["at_max"].get(metric)} there. Raise max_amount or try another modifier')
        return _clean(answer)
    return _safe(run)


_RESIST_GAPS = ("Fire", "Cold", "Lightning", "Chaos")
_ATTRIBUTE_GAPS = (("Strength", "Str"), ("Dexterity", "Dex"), ("Intelligence", "Int"))
_POOL_GAPS = (("Spirit", "+# to Spirit"), ("Mana", "+# to maximum Mana"), ("Life", "+# to maximum Life"))


def _gap_kinds() -> Dict[str, Dict[str, Any]]:
    """What fix_gaps checks. Each kind: the PoB stats it reads, `meets` (no gap), `better`
    (how a change moves it: the stat and whether higher is better), the modifier that
    closes it, and a plain description of the problem from PoB's numbers."""
    kinds: Dict[str, Dict[str, Any]] = {}
    for element in _RESIST_GAPS:
        missing, value = f"Missing{element}Resist", f"{element}Resist"
        kinds[element.lower()] = {
            "stats": [value, missing], "meets": _goal(missing, 0, True), "better": (missing, False),
            "modifier": f"+#% to {element} Resistance", "element": element != "Chaos",
            "problem": lambda s, e=element, v=value, m=missing: f"{e} resistance is {s.get(v)}%, {s.get(m)}% below its cap"}
    for name, key in _ATTRIBUTE_GAPS:
        kinds[name.lower()] = {
            "stats": [key, "Req" + key], "meets": _goal(key, "Req" + key, False), "better": (key, True),
            "modifier": f"+# to {name}", "attribute": name,
            "problem": lambda s, n=name, k=key: f"{n} is {s.get(k)}, the build's gems and items need {s.get('Req' + k)}"}
    for pool, lever in _POOL_GAPS:
        unreserved = pool + "Unreserved"
        kinds[pool.lower()] = {
            "stats": [pool, unreserved], "meets": _goal(unreserved, 0, False), "better": (unreserved, True),
            "modifier": lever,
            "problem": lambda s, p=pool, u=unreserved: f"{p} is over-reserved (unreserved {s.get(u)})"}
    return kinds


@mcp.tool()
def fix_gaps(gaps: Optional[List[str]] = None, max_path_cost: int = 3, passives: int = 3,
             config: Optional[Dict[str, Any]] = None, verify: bool = True) -> Dict[str, Any]:
    """What closes the open build's gaps: resistances below their cap, Strength, Dexterity
    or Intelligence below what its gems and items need, and Spirit, Mana or Life pools
    reserved past zero. For each gap PoB shows, it answers two ways, all measured by PoB
    on a hidden copy (the open build is not changed and nothing is saved):

    * `modifier`: the smallest amount of the matching modifier that closes it ("+#% to
      Fire Resistance", "+# to Strength", "+# to Spirit", ...), found like solve_for: what
      an item, rune or other source must add. `together` has "+#% to all Elemental
      Resistances" / "+# to all Attributes" when two or more such gaps are open.
    * `passives`: unallocated Normal and Notable passives within `max_path_cost` points
      whose whole path helps most per point (attribute nodes set to the attribute
      needed), how far each gets (`after`), whether it closes the gap (`closes`), and the
      other headline stats it moves. `passives` caps the rows per gap.

    gaps: which to check, any of fire, cold, lightning, chaos, strength, dexterity,
    intelligence, spirit, mana, life (default all). config: as evaluate_many.
    verify: each modifier answer and the best passive of each gap are re-checked with
    PoB's full calculation (see solve_for and evaluate_many).
    """
    def run() -> Dict[str, Any]:
        kinds = _gap_kinds()
        wanted = [g.strip().lower() for g in (gaps or list(kinds))]
        bad = [g for g in wanted if g not in kinds]
        if bad:
            raise ValueError(f"unknown gap {', '.join(bad)}; use {', '.join(kinds)}")
        if max_path_cost < 0:
            raise ValueError("max_path_cost is 0 (no passives) or more")
        gap_stats = [s for g in wanted for s in kinds[g]["stats"]]
        keys = list(dict.fromkeys(gap_stats + list(HEADLINE)))
        settings = _config_settings(config)
        started = datetime.now()
        with Bridge(timeout=120.0) as bridge:
            with WhatIf(bridge.read(), fields=keys, bridge=bridge, config=settings or None) as wi:
                fast_base = dict(wi.base)
                full_base, _ = wi.check([])
                base = full_base or fast_base
                found = [g for g in wanted if all(s in base for s in kinds[g]["stats"])
                         and not kinds[g]["meets"](base)]
                answer: Dict[str, Any] = {"source": "Path of Building",
                                          "base": {k: base[k] for k in gap_stats if k in base}}
                unread = [g for g in wanted if not all(s in base for s in kinds[g]["stats"])]
                if unread:
                    answer["not_reported"] = unread
                differs = {k: {"fast": fast_base.get(k), "full": base.get(k)} for k in gap_stats
                           if k in base and not _same(fast_base.get(k), base[k])}
                if differs:
                    answer["fast_differs"] = {"note": "PoB's fast calculation of the build differs from its full one "
                                                      "for these stats; gaps are read from the full one",
                                              "fields": differs}
                if not found:
                    answer.update(gaps=[], note="PoB shows none of these gaps: " + ", ".join(wanted))
                    return answer
                rows: Dict[str, Dict[str, Any]] = {}
                for g in found:
                    kind = kinds[g]
                    rows[g] = {"gap": g, "problem": kind["problem"](base),
                               "stats": {s: base[s] for s in kind["stats"]},
                               "modifier": _gap_solve(_solve(wi, kind["modifier"], kind["meets"],
                                                             MAX_SOLVE_AMOUNT // 10, verify), kind["stats"], base)}
                together = []
                for label, members, lever in (
                        ("elemental", [g for g in found if kinds[g].get("element")], "+#% to all Elemental Resistances"),
                        ("attributes", [g for g in found if kinds[g].get("attribute")], "+# to all Attributes")):
                    if len(members) >= 2:
                        def meets_all(stats: Dict[str, Any], members: List[str] = members) -> bool:
                            return all(kinds[m]["meets"](stats) for m in members)
                        keep = [s for m in members for s in kinds[m]["stats"]]
                        together.append({"gaps": members, "modifier": _gap_solve(
                            _solve(wi, lever, meets_all, MAX_SOLVE_AMOUNT // 10, verify), keep, base)})
                if max_path_cost and passives > 0:
                    _gap_passives(bridge, wi, kinds, found, rows, fast_base, max_path_cost, passives, verify)
        answer["gaps"] = list(rows.values())
        if together:
            answer["together"] = together
        answer["note"] = ("a modifier amount is what an item, rune or other source must add (find_mods lists "
                          "mods that grant it); apply a passive path with edit_build")
        answer["seconds"] = round((datetime.now() - started).total_seconds(), 1)
        return _clean(answer)
    return _safe(run)


def _gap_passives(bridge: Bridge, wi: WhatIf, kinds: Dict[str, Dict[str, Any]], found: List[str],
                  rows: Dict[str, Dict[str, Any]], base: Dict[str, Any], max_path_cost: int,
                  per_gap: int, verify: bool) -> None:
    """Measure every reachable Normal and Notable passive's path once, then pick the best
    per gap; paths with an attribute node are measured again with it set to each
    attribute a gap needs. The best passive of each gap is re-checked with the full calculation."""
    candidates, found_paths = _reachable(bridge, ["Normal", "Notable"], max_path_cost)
    trials: List[Dict[str, Any]] = []
    labels: List[Tuple[Dict[str, Any], List[Dict[str, Any]], Optional[str]]] = []
    attributes = [kinds[g]["attribute"] for g in found if kinds[g].get("attribute")]
    for node, path in zip(candidates, found_paths):
        if not path:
            continue
        ids = [int(step["id"]) for step in path]
        trials.append({"add": ids})
        labels.append((node, path, None))
        attribute_nodes = [str(step["id"]) for step in path if step.get("attribute")]
        for name in attributes if attribute_nodes else []:
            trials.append({"add": ids, "attributes": {n: name for n in attribute_nodes}})
            labels.append((node, path, name))
    if not trials:
        for g in found:
            rows[g]["passives"] = []
        return
    results = wi.eval(trials, dedupe=True)
    best_checks: List[Tuple[str, Dict[str, Any], Dict[str, Any]]] = []
    for g in found:
        kind = kinds[g]
        stat, higher = kind["better"]
        picks = []
        for trial, (node, path, attribute), result in zip(trials, labels, results):
            if not result.get("ok"):
                continue
            after = result.get("out") or {}
            moved = after.get(stat, base.get(stat))
            if not isinstance(moved, (int, float)) or not isinstance(base.get(stat), (int, float)):
                continue
            gain = (moved - base[stat]) if higher else (base[stat] - moved)
            if gain <= 0:
                continue
            entry: Dict[str, Any] = {
                "node": node["id"], "name": node["name"], "type": node.get("type"), "points": len(path),
                "allocate": trial["add"], "after": {s: after.get(s) for s in kind["stats"]},
                "closes": kind["meets"](after), "per_point": gain / len(path),
                "other_changes": {k: {"after": v, "change": v - base[k]} for k, v in after.items()
                                  if k in HEADLINE and k in base and v != base[k] and k not in kind["stats"]}}
            if attribute:
                entry["attributes"] = trial["attributes"]
            picks.append((entry, trial, after))
        picks.sort(key=lambda p: (p[0]["per_point"], p[0]["closes"], -p[0]["points"]), reverse=True)
        rows[g]["passives"] = [p[0] for p in picks[:per_gap]]
        if verify and picks:
            best_checks.append((g, picks[0][1], picks[0][2]))
    if best_checks:
        _, checks = wi.check([trial for _, trial, _ in best_checks])
        for (g, _trial, fast), check in zip(best_checks, checks):
            top = rows[g]["passives"][0]
            if not check.get("ok"):
                top["verified"] = {"ok": False, "error": check.get("error", "PoB could not calculate this change")}
                continue
            full = check.get("out") or {}
            stats = kinds[g]["stats"]
            diff = {k: {"fast": fast.get(k), "full": full.get(k)} for k in stats if not _same(fast.get(k), full.get(k))}
            top["verified"] = {"ok": True, "matches": not diff, "closes": kinds[g]["meets"](full)}
            if diff:
                top["verified"]["differences"] = diff


def _passive_names() -> Dict[int, Dict[str, Any]]:
    """Node id -> name and type from PoB's tree; empty when PoB cannot say."""
    try:
        reply = _request("look_passives", limit=5000, rank=True)
        return {int(n["id"]): n for n in reply.get("passives", [])}
    except Exception:  # noqa: BLE001 - names are a nicety, the ids still stand
        return {}


def _differences(xml_a: str, xml_b: str) -> Dict[str, Any]:
    return describe_diff(Build.loads(xml_a), Build.loads(xml_b), _passive_names())


def _build_xml(ref: str) -> str:
    return _open_xml() if ref == "open" else _library_file(ref)


@mcp.tool()
def diff_builds(a: str, b: str = "open") -> Dict[str, Any]:
    """What differs between two builds, in plain terms: gear, passives, gems, configuration.

    a, b: a path in PoB's build folder, or "open" for the build open in PoB. Nothing is
    changed. Shows items per slot (name and modifier lines only on one side), allocated
    passives only in a or only in b (with names), gem differences per socket group, and
    Configuration differences. For the numbers, use compare_builds.
    """
    def run() -> Dict[str, Any]:
        return {"source": "Path of Building", "a": a, "b": b,
                **_differences(_build_xml(a), _build_xml(b))}
    return _safe(run)


@mcp.tool()
def compare_builds(a: str, b: str = "open", fields: Optional[List[str]] = None,
                   differences: bool = True) -> Dict[str, Any]:
    """PoB's numbers for two builds side by side, and what differs between them.

    Each is a path in PoB's build folder, or "open". differences=false leaves out the
    gear, passive, gem and configuration differences (see diff_builds).
    """
    def run() -> Dict[str, Any]:
        xml_a, xml_b = _build_xml(a), _build_xml(b)
        first, second = _calc(xml_a, fields), _calc(xml_b, fields)
        out = {"source": "Path of Building", "a": a, "b": b, "stats": _delta(first["stats"], second["stats"])}
        if differences:
            out["differences"] = _differences(xml_a, xml_b)
        return out
    return _safe(run)


# ---------------------------------------------------------------------------
# leveling plans and party play
# ---------------------------------------------------------------------------

LEVELING_SECONDS = 180


def _named(ids: List[int], names: Dict[int, str]) -> List[Dict[str, Any]]:
    return [{"id": n, "name": names.get(n, "")} for n in ids]


@mcp.tool()
def leveling_plan(metric: str = "CombinedDPS", goals: Optional[Dict[str, float]] = None,
                  checkpoints: Optional[List[int]] = None, gems: bool = True, items: bool = True,
                  fields: Optional[List[str]] = None, max_seconds: int = LEVELING_SECONDS) -> Dict[str, Any]:
    """A leveling plan for the open build: the order to take its passives in, the character
    level PoB says each step needs, and PoB's numbers at earlier levels. Works on hidden
    copies; the open build is not changed.

    The order: the finished tree is taken apart in a hidden copy, each time removing the
    branch (an end passive and the travel passives only it needs) that loses least per
    point by `metric` (or weighted `goals`, as evaluate_many), measured with PoB's fast
    calculator. Read backwards, that is the order to allocate: the branch worth most per
    point first, each from the tree outwards, so every step keeps the tree connected. It
    is measured at the build's own level with its own gear and gems. Class start,
    ascendancy, weapon-set and quest reward passives are not ordered; they stay as in the
    build.

    The levels: the steps are taken in that order in the hidden copy and, after each,
    PoB's own "Required Level" for that many points (its top bar: quest points per act and
    extra points included) is read.

    checkpoints: character levels to show (default 10, 20, ... 90; those below the build's
      level are used, plus the build's level). Each is PoB's full calculation of a fresh
      copy at that level, with the passives not reached by then taken out, and:
    gems: true (default) puts each gem at the highest of its levels (up to the build's
      own) whose requirement the character meets, and switches off a gem whose level 1
      needs more. items: true (default) takes off items that need a higher level (with no
      weapon a weapon skill shows no damage); false keeps the build's gear.
    fields: stats per checkpoint (default the get_stats headline list).
    max_seconds: time for ordering the passives (30 to 600).

    Returns `order` (each step: passives, required_level, points_used and what that branch
    was worth per point when it was measured), `checkpoints` (level, steps and passives
    by then, the passives new since the last checkpoint, PoB's stats, gems lowered or
    switched off, items taken off), `gems` (the level each gem can first be used at, and
    the level its build level needs) and `items` (each item's level requirement).
    """
    def run() -> Dict[str, Any]:
        import time

        from . import level_plan

        if not 30 <= max_seconds <= 600:
            raise ValueError("max_seconds is 30 to 600")
        objective = Objective.parse(metric, goals, None)
        keys = objective.keys(fields or HEADLINE)
        deadline = time.monotonic() + max_seconds
        xml = _open_xml()
        with WhatIf(xml, fields=keys, timeout=180) as wi:
            objective.check(wi.base)
            tree = wi.links()
            names = {n["id"]: n["name"] for n in tree["nodes"]}
            links = {n["id"]: n["links"] for n in tree["nodes"]}
            fixed = [n["id"] for n in tree["nodes"] if n["fixed"]]
            orderable = {n["id"] for n in tree["nodes"] if not n["fixed"]}
            if not orderable:
                raise ValueError("the open build has no passives to order")
            build_level = int(tree.get("level") or 1)
            levels = level_plan.checkpoint_levels(checkpoints, build_level)
            removed, trials, anchored = level_plan.peel(wi, objective, links, orderable, set(links), deadline)
            units = list(reversed(removed))
            steps = [list(reversed(u["nodes"])) for u in units]
            walk = wi.steps(steps)
            bridge = wi.bridge
            required = list(walk.get("levels") or [])
            used = list(walk.get("points_used") or [])
            order = []
            for i, (unit, nodes) in enumerate(zip(units, steps)):
                order.append({"step": i + 1, "passives": _named(nodes, names),
                              "required_level": required[i] if i < len(required) else None,
                              "points_used": used[i] if i < len(used) else None,
                              ("gain_per_point" if not objective.weighted else "score_per_point"):
                                  round(unit["per_point"], 4) + 0.0})
            rows = []
            taken = 0
            for level in levels:
                count = len(steps) if level >= build_level else level_plan.steps_by_level(required, level)
                have = {n for s in steps[:count] for n in s}
                remove = sorted(orderable - have - set(anchored))
                check = bridge.request("lvl_check", xml=xml, level=level, remove=remove, gems=gems,
                                       items=items, fields=keys, timeout=120)
                new = [n for s in steps[taken:count] for n in s]
                rows.append({"level": level, "steps": count, "points_used": check.get("points_used"),
                             "new_passives": _named(new, names),
                             "stats": _pick(check.get("stats") or {}, keys),
                             "gems_lowered": check.get("gems_lowered") or [],
                             "gems_off": check.get("gems_off") or [],
                             "items_off": check.get("items_off") or []})
                if any(str(i.get("slot")) in ("Weapon 1", "Weapon 2") for i in rows[-1]["items_off"]):
                    rows[-1]["note"] = ("the build's weapon needs a higher level, so it is off here and a "
                                        "weapon skill shows little or no damage; items=false keeps the gear")
                taken = max(taken, count)
        kept = [{"id": n, "name": names.get(n, "")} for n in fixed]
        notes = ["The order is measured at the build's own level with its own gear and gems; "
                 "a checkpoint shows PoB's numbers for that order at that level.",
                 "Class start, ascendancy, weapon-set and quest reward passives stay as in the build at every "
                 "checkpoint (PoB does not say which act gives each quest reward).",
                 "Gem levels follow PoB's level requirements; how the game hands out gems is not modelled."]
        if anchored:
            notes.append("Some passives are needed by passives that stay (e.g. the path to a weapon-set passive); "
                         "they are taken first, before step 1: " + ", ".join(names.get(n, str(n)) for n in anchored))
        if items:
            notes.append("Items that need a higher level are taken off at each checkpoint; pass items=false to keep "
                         "the build's gear.")
        return {"source": "Path of Building", **objective.summary(wi.base),
                "build_level": build_level, "start_required_level": walk.get("start"),
                "kept": kept, "taken_first": _named(anchored, names), "order": order, "checkpoints": rows,
                "gems": tree.get("gems") or [], "items": tree.get("items") or [], "trials": trials,
                "notes": notes}
    return _safe(run)


def _any_build_xml(ref: str) -> str:
    """XML of "open", a build in PoB's build folder, or a build code or link."""
    text = (ref or "").strip()
    if not text:
        raise ValueError("give a build: \"open\", a path in PoB's build folder, or a build code or link")
    if text == "open":
        return _open_xml()
    if text.lower().startswith(("http://", "https://")) or (len(text) > 200 and " " not in text):
        return _request("code_decode", code=_code_from(text))["xml"]
    return _library_file(text)


@mcp.tool()
def party_export(build: str = "open") -> Dict[str, Any]:
    """What a build gives its party, as PoB exports a support character ("Export Support"
    in the Import/Export tab): its auras with their effect, curses and marks, warcries,
    link skills, conditions and modifiers it puts on the enemy, and the stats party
    members see. Nothing is changed.

    build: "open" (default), a path in PoB's build folder, or a build code or link.
    Returns `buffs` (kind, name, effect_percent: PoB's effect multiplier as a percent),
    `curse_limit` and `sections`, the text PoB writes for each part, which party_apply
    puts into another build's Party tab.
    """
    def run() -> Dict[str, Any]:
        reply = _request("party_export", timeout=60, xml=_any_build_xml(build))
        return {"source": "Path of Building", "build": build, "buffs": reply.get("buffs") or [],
                "curse_limit": reply.get("curse_limit"), "sections": reply.get("sections") or []}
    return _safe(run)


@mcp.tool()
def party_apply(support: str = "", apply: bool = False, clear: bool = False,
                fields: Optional[List[str]] = None) -> Dict[str, Any]:
    """Put a support build into the open build's Party tab and show what it changes, with
    PoB's numbers before and after (its full calculation, Party tab effects included).

    support: the support build: a path in PoB's build folder, or a build code or link.
    What it gives is read as party_export does and replaces whatever the Party tab
    imported before (like PoB's Party tab import with "All" and Append off).
    clear: true empties the Party tab instead (support is then not needed).
    apply: false (default) only measures, on a hidden copy. true puts it into the open
    build in PoB (not saved), with one undo_edit step.
    fields: stats to show (default the get_stats headline list).
    """
    def run() -> Dict[str, Any]:
        from . import party

        if not clear and not support:
            raise ValueError("give support (a build path, code or link), or clear=true")
        sections: List[Dict[str, str]] = []
        buffs: List[Any] = []
        if not clear:
            reply = _request("party_export", timeout=60, xml=_any_build_xml(support))
            sections = [s for s in (reply.get("sections") or []) if s.get("name") in party.SECTIONS]
            buffs = reply.get("buffs") or []
        original = _open_xml()
        build = Build.loads(original)
        change = party.set_imported(build, sections)
        before = _calc(original, fields)["stats"]
        after = _calc(build.to_xml(), fields)["stats"]
        out: Dict[str, Any] = {"source": "Path of Building", "support": None if clear else support,
                               "buffs": buffs, **change, "stats": _delta(before, after)}
        if apply:
            _guard()
            with LiveSession() as session:
                current = session.read_xml()
                live = Build.loads(current)
                party.set_imported(live, sections)
                info = session.info()
                try:
                    session.push(live, save=False)
                except Exception:
                    _rollback(session, current)
                    raise
                step = undo.push(current, file=info.file, name=info.name,
                                 changes=[{"party": change["party_after"], "support": out["support"]}])
            out["applied"] = True
            out["undo"] = f"undo_edit restores the Party tab as it was (step {step})"
        else:
            out["applied"] = False
        return out
    return _safe(run)


# ---------------------------------------------------------------------------
# game data (read live from PoB's own tables; nothing is stored here)
# ---------------------------------------------------------------------------


def _look(command: str, **params: Any) -> Dict[str, Any]:
    return _safe(_request, command, **{k: v for k, v in params.items() if v is not None})


@mcp.tool()
def find_gems(query: str = "", support: Optional[bool] = None, in_description: bool = False,
              limit: int = 30) -> Dict[str, Any]:
    """Search PoB's skill and support gems by name, tags or type ("cold projectile", "minion").

    support=true for supports only, false for skills only. Every word must match.
    """
    return _look("look_gems", query=query, support=support, in_description=in_description, limit=limit)


@mcp.tool()
def gem_info(name: str) -> Dict[str, Any]:
    """One gem from PoB's data: description, tags, skill types, requirements, max level;
    for supports, the skill types they support."""
    return _look("look_gem", name=name)


@mcp.tool()
def find_spectres(query: str = "", category: str = "", recommended: bool = False,
                  limit: int = 30) -> Dict[str, Any]:
    """Search PoB's spectre and beast library by name, area, skill or category.

    category: Beast, Humanoid, Eldritch, Construct, Demon or Undead. recommended=true
    keeps only the ones PoB's own library marks as recommended spectres or beasts.
    Every word of query must match.
    """
    return _look("look_spectres", query=query, category=category or None,
                 recommended=recommended or None, limit=limit)


@mcp.tool()
def spectre_info(name: str) -> Dict[str, Any]:
    """One spectre or beast from PoB's library: life and damage scaling, resistances (as a
    spectre and as a companion), reservation costs, where it spawns and its skills."""
    return _look("look_spectre", name=name)


@mcp.tool()
def find_uniques(query: str = "", slot: str = "", full: bool = False, limit: int = 20) -> Dict[str, Any]:
    """Search PoB's unique items by name, base or mod text ("minion", "spirit").

    slot narrows by item type or base ("ring", "bow", "body armour"). full=true adds
    variants, requirements and the item text, which edit_build's item change accepts.
    """
    return _look("look_uniques", query=query, slot=slot or None, full=full, limit=limit)


@mcp.tool()
def find_mods(query: str = "", item_type: str = "", affix: str = "", kind: str = "",
              limit: int = 30) -> Dict[str, Any]:
    """Search the item mods PoB knows ("maximum life", "attack speed"), with tiers and levels.

    item_type: e.g. "ring", "boots", "bow"; affix: "Prefix" or "Suffix"; kind: the mod
    list (Item, Jewel, Flask, Charm, Runes, Corruption, Desecrated, ...; default: those).
    """
    return _look("look_mods", query=query, item_type=item_type or None, affix=affix or None,
                 kind=kind or None, limit=limit)


@mcp.tool()
def find_passives(query: str = "", type: str = "", ascendancy: str = "", unallocated: bool = False,
                  limit: int = 25) -> Dict[str, Any]:
    """Search the passive tree by name or stat text ("life", "projectile speed").

    type: "Notable", "Keystone", "Normal" or "Socket"; ascendancy: an ascendancy name.
    With a build open, each result says whether it is allocated and how many points it
    needs, nearest first.
    """
    return _look("look_passives", query=query, type=type or None, ascendancy=ascendancy or None,
                 unallocated=unallocated, limit=limit)


@mcp.tool()
def passive_path(node: str) -> Dict[str, Any]:
    """The shortest path PoB finds from the open build's tree to a passive (name or id):
    the points needed and every node on the way. Allocate them with edit_build. A quest
    reward passive stands alone and costs 0 points."""
    return _look("look_path", node=node)


_NODE_COLORS = {"Keystone": "#e8b84a", "Notable": "#5aa9e6"}


def _route_svg(shape: Dict[str, Any]) -> str:
    """Draw the allocated tree around a route: grey = allocated, green = new, red = avoided."""
    nodes = {n["id"]: n for key in ("have", "route", "avoid") for n in shape.get(key, [])}
    new_ids = {n["id"] for n in shape.get("route", [])}
    avoid_ids = {n["id"] for n in shape.get("avoid", [])}
    keep = [n for n in nodes.values() if n["id"] in new_ids or n["id"] in avoid_ids]
    xs = [n["x"] for n in keep] or [0]
    ys = [n["y"] for n in keep] or [0]
    pad = 900
    x0, x1, y0, y1 = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
    visible = {i: n for i, n in nodes.items() if x0 <= n["x"] <= x1 and y0 <= n["y"] <= y1}
    scale = 900.0 / max(x1 - x0, y1 - y0)

    def px(n: Dict[str, Any]) -> str:
        return f'{(n["x"] - x0) * scale:.1f}', f'{(n["y"] - y0) * scale:.1f}'

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {(x1 - x0) * scale:.0f} {(y1 - y0) * scale:.0f}" '
             'width="900" font-family="sans-serif" font-size="9"><rect width="100%" height="100%" fill="#14161a"/>']
    for a, b in shape.get("edges", []):
        if a in visible and b in visible:
            on_route = (a in new_ids or b in new_ids) and not (a in avoid_ids or b in avoid_ids)
            (ax, ay), (bx, by) = px(visible[a]), px(visible[b])
            color = "#4cc38a" if on_route else "#3a3f47"
            parts.append(f'<line x1="{ax}" y1="{ay}" x2="{bx}" y2="{by}" stroke="{color}" '
                         f'stroke-width="{2.5 if on_route else 1}"/>')
    for node in visible.values():
        cx, cy = px(node)
        big = node["type"] in ("Keystone", "Notable")
        if node["id"] in avoid_ids:
            fill = "#e5484d"
        elif node["id"] in new_ids:
            fill = "#4cc38a"
        else:
            fill = "#6b7280"
        radius = 6 if big else 3.5
        ring = _NODE_COLORS.get(node["type"], "none")
        parts.append(f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="{fill}" stroke="{ring}" stroke-width="1.5"/>')
        if big and (node["id"] in new_ids or node["id"] in avoid_ids or node["id"] == shape.get("target")):
            parts.append(f'<text x="{float(cx) + 8:.1f}" y="{float(cy) + 3:.1f}" fill="#e6e8eb">{_xml_escape(str(node["name"]))}</text>')
    parts.append("</svg>")
    return "".join(parts)


def _xml_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


@mcp.tool()
def find_routes(node: str, via: Optional[List[str]] = None, avoid: Optional[List[str]] = None,
                render: bool = False) -> Dict[str, Any]:
    """A route from the open build's tree to a passive (name or id) that passes through the
    passives in `via` (in order) and keeps clear of the ones in `avoid`.

    Same walking rules as PoB's own path finder. Answers the points needed, every node on
    the way (ready for an edit_build `allocate`) and how many extra points the constraints
    cost against the plain shortest path. If the avoided passives block every way in it says
    so. render=true also draws the route (green new nodes, red avoided, grey allocated) and
    returns the path of the SVG file. Nothing in the build changes.
    """
    def run() -> Dict[str, Any]:
        answer = _request("look_route", node=node, via=list(via or []), avoid=list(avoid or []),
                          render=bool(render))
        shape = answer.pop("shape", None)
        if shape and answer.get("reachable"):
            folder = control.STATE_DIR / "renders"
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / f"route-{datetime.now():%Y%m%d-%H%M%S}.svg"
            target.write_text(_route_svg(shape), encoding="utf-8")
            answer["render"] = str(target)
        return answer
    return _safe(run)


# ---------------------------------------------------------------------------
# build codes and links (PoB's own format and build-site list)
# ---------------------------------------------------------------------------


def _http(url: str, data: Optional[bytes] = None) -> str:
    import urllib.request

    request = urllib.request.Request(url, data=data, headers={"User-Agent": "pob2-mcp"})
    if data is not None:
        request.add_header("Content-Type", "application/x-www-form-urlencoded")
    import urllib.error

    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - https sites from PoB's list
            return response.read().decode("utf-8", errors="replace").strip()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise ValueError(f"the site has no build at {url} (it may have been removed or the link is wrong)") from exc
        raise ValueError(f"the site answered {exc.code} {exc.reason} for {url}") from exc
    except urllib.error.URLError as exc:
        raise ValueError(f"could not reach {url}: {exc.reason}") from exc


def _code_from(code_or_link: str) -> str:
    text = code_or_link.strip()
    if not text.lower().startswith(("http://", "https://")):
        return text
    site = _request("code_site", link=text)
    if not site.get("download_url"):
        raise ValueError("Path of Building does not know that site; it reads links from: "
                         + ", ".join(site.get("sites") or []))
    return _http(site["download_url"])


@mcp.tool()
def export_build_code(path: str = "") -> Dict[str, Any]:
    """The build code (as PoB's Import/Export tab makes it) for the open build, or for a
    saved build given its path in PoB's build folder. Paste it into PoB or a build site."""
    def run() -> Dict[str, Any]:
        if path:
            return {"path": path, **_request("code_encode", xml=_library_file(path))}
        return _request("code_encode")
    return _safe(run)


@mcp.tool()
def import_build(code_or_link: str, name: str = "Imported build", save_as: str = "",
                 discard_unsaved: bool = False) -> Dict[str, Any]:
    """Open a build from a build code or a link from a build site PoB knows (pobb.in,
    poe.ninja, Maxroll, pob.codes, poe2db, pastebin, ...). It opens as a new build in PoB;
    save_as also saves it into PoB's build folder (e.g. "guides/Ice Shot")."""
    def run() -> Dict[str, Any]:
        code = _code_from(code_or_link)
        xml = _request("code_decode", code=code)["xml"]
        opened = _request("lib_new", name=name, xml=xml, discard=discard_unsaved)
        result: Dict[str, Any] = {"opened": opened}
        if save_as:
            result["saved"] = _request("lib_save_as", path=save_as)
        with Bridge() as bridge:
            result["build"] = {k: v for k, v in bridge.info().items() if k in ("name", "class", "ascendancy", "level")}
        return result
    return _safe(run)


@mcp.tool()
def share_build(site: str = "pobb.in", confirm: bool = False) -> Dict[str, Any]:
    """Upload the open build to a build site and return its public link (as PoB's
    Export does). Anyone with the link can see the build: ask the user, then pass confirm=true."""
    if not confirm:
        return {"error": "not uploaded: the link is public; ask the user, then pass confirm=true"}

    def run() -> Dict[str, Any]:
        target = _request("code_site", label=site)
        if not target.get("post_url"):
            raise ValueError(f"PoB has no upload address for {site}")
        code = _request("code_encode")["code"]
        reply = _http(target["post_url"], data=(target.get("post_fields") or "").encode() + code.encode())
        return {"site": target["label"], "link": (target.get("code_out") or "") + reply}
    return _safe(run)


# ---------------------------------------------------------------------------
# character import (PoB's own Import tab, its login and the game's API)
# ---------------------------------------------------------------------------


def _wait_import_tab(done, timeout: float = 45.0) -> Dict[str, Any]:
    """Poll PoB's Import tab until done(status) is true; PoB works in the background."""
    import time

    deadline = time.monotonic() + timeout
    status = _request("char_status")
    while not done(status):
        if time.monotonic() > deadline:
            raise RuntimeError(f"Path of Building did not finish in time: {status.get('status')}")
        time.sleep(0.4)
        status = _request("char_status")
    return status


def _wait_out_rate_limit(status: Dict[str, Any]) -> bool:
    """The game's API limits how often PoB may ask; PoB says how long to wait."""
    import re
    import time

    match = re.search(r"try again in (\d+) seconds", str(status.get("status") or ""))
    if not match:
        return False
    time.sleep(min(int(match.group(1)), 60) + 1)
    return True


def _character_list() -> Dict[str, Any]:
    status = _wait_import_tab(lambda st: st["mode"] not in ("AUTHENTICATION",) or not st["logged_in"], 10)
    if not status["logged_in"]:
        raise RuntimeError("not logged in to the Path of Exile API: call character_login, let the user log in "
                           "on pathofexile.com in the browser, then try again")
    for _attempt in range(3):
        if status["mode"] == "SELECTCHAR":
            break
        _request("char_list")
        status = _wait_import_tab(lambda st: not st["busy"] and st["mode"] != "DOWNLOADCHARLIST")
        _wait_out_rate_limit(status)
    if status["mode"] != "SELECTCHAR":
        raise RuntimeError(f"Path of Building could not get the character list: {status.get('status')}")
    return status


@mcp.tool()
def character_login() -> Dict[str, Any]:
    """Log Path of Building in to the Path of Exile API (needed once for character import;
    PoB keeps the login). Opens pathofexile.com in the user's browser: the user must log
    in there and allow Path of Building. Then call list_characters."""
    return _safe(_request, "char_login")


@mcp.tool()
def list_characters() -> Dict[str, Any]:
    """The characters on the logged-in Path of Exile account (name, class, level, league),
    fetched by Path of Building's Import tab."""
    def run() -> Dict[str, Any]:
        status = _character_list()
        return {"characters": status.get("characters", []), "status": status.get("status")}
    return _safe(run)


@mcp.tool()
def import_character(name: str, tree: bool = True, items: bool = True, new_build: bool = True,
                     save_as: str = "", delete_jewels: bool = True, delete_skills: bool = True,
                     delete_equipment: bool = True, ignore_weapon_swap: bool = False,
                     discard_unsaved: bool = False) -> Dict[str, Any]:
    """Import a character from the game, as PoB's Import tab does ("Passive Tree and Jewels",
    "Items and Skills", the same tick boxes). The quest reward passives come in with the tree.

    new_build=true (default) opens a fresh build named after the character first, so no
    saved build is touched; false imports into the open build (undo_edit can revert it).
    save_as saves the result into PoB's build folder (e.g. "imports/MyChar"). Needs
    character_login once.
    """
    def run() -> Dict[str, Any]:
        _guard()
        original = None
        if new_build:
            _request("lib_new", name=name, discard=discard_unsaved)
        else:
            with LiveSession() as session:
                original, info = session.read_xml(), session.info()
        status = _character_list()
        names = {c["name"].lower(): c for c in status.get("characters", [])}
        if name.lower() not in names:
            raise ValueError(f"no character called {name!r}; the account has: "
                             + ", ".join(c["name"] for c in status.get("characters", [])))
        steps = []
        for part, wanted in (("tree", tree), ("items", items)):
            if not wanted:
                continue
            for _attempt in range(3):
                started = _request("char_import", name=name, part=part, delete_jewels=delete_jewels,
                                   delete_skills=delete_skills, delete_equipment=delete_equipment,
                                   ignore_weapon_swap=ignore_weapon_swap)
                finished = _wait_import_tab(lambda st: not st["busy"])
                if (finished.get("last_import") or {}).get("done") or not _wait_out_rate_limit(finished):
                    break
                _character_list()  # a rate-limited import leaves the tab without its list
            record = finished.get("last_import") or {}
            if not record.get("done"):
                raise RuntimeError(f"Path of Building could not import the {part}: {finished.get('status')}")
            steps.append({"part": part, "character": started.get("character"), "pob_says": finished.get("status")})
        result: Dict[str, Any] = {"imported": steps, "character": names[name.lower()]}
        if original is not None:
            undo.push(original, file=info.file, name=info.name, changes=[{"import_character": name}])
            result["undo"] = "undo_edit restores the build as it was before the import"
        if save_as:
            result["saved"] = _request("lib_save_as", path=save_as)
        result["stats"] = _calc(_open_xml())["stats"]
        return result
    return _safe(run)


# ---------------------------------------------------------------------------
# sanity checks and scenarios
# ---------------------------------------------------------------------------


@mcp.tool()
def build_warnings() -> Dict[str, Any]:
    """What PoB itself flags about the open build: the lines of its red "Warnings" badge
    (a Strength, Dexterity or Intelligence requirement you do not meet, too many passive
    or ascendancy points, an unreserved Life, Mana or Spirit pool below zero, damage over
    the game's limit, jewel or socket limits, ...), plus PoB's own numbers for each
    resistance (value, how much is missing to the cap, how much is over it) and for each
    reservation pool (total, unreserved, reserved).

    `quest_rewards` lists PoB's quest reward passives (free passives standing alone on the
    tree; PoB 0.27 moved quest rewards there from the Configuration tab) with whether each
    is taken and, for pick-one rewards, the options and the one chosen.

    `attention` lists the resistances below their cap, the pools with nothing unreserved
    and quest reward passives not taken, so the problems are easy to spot. The open build
    is not changed.
    """
    def run() -> Dict[str, Any]:
        answer = _request("look_warnings")
        attention = []
        for res in answer.get("resists", []):
            if (res.get("missing") or 0) > 0:
                attention.append(f"{res['type']} resistance is {res['value']}%, {res['missing']}% below its cap")
        for pool in answer.get("reservation", []):
            if pool["unreserved"] < 0:
                attention.append(f"{pool['pool']} is over-reserved (unreserved {pool['unreserved']})")
            elif pool["total"] and pool["unreserved"] == 0:
                attention.append(f"{pool['pool']} is fully reserved")
        rewards = answer.get("quest_rewards") or []
        missing = [r["name"] for r in rewards if not r.get("allocated")]
        unchosen = [r["name"] for r in rewards if r.get("allocated") and r.get("options") and not r.get("chosen")]
        if missing:
            attention.append(f"{len(missing)} of {len(rewards)} quest reward passives are not taken: "
                             + ", ".join(missing) + " (edit_build {\"type\": \"quest_rewards\"} and "
                             "\"choose\" take them; a character still in the campaign may not have them yet)")
        if unchosen:
            attention.append("quest reward passives taken without choosing an option give nothing: "
                             + ", ".join(unchosen) + " (edit_build \"choose\")")
        answer["attention"] = attention
        answer["source"] = "Path of Building"
        return answer
    return _safe(run)


@mcp.tool()
def explain_stat(stat: str = "", minion: bool = False, limit: int = 6, max_rows: int = 40) -> Dict[str, Any]:
    """How PoB arrived at a number: the rows of PoB's Calcs tab that show the stat, each
    with the value PoB displays there and the breakdown PoB pops up when you hover the
    row: its formula lines (e.g. "5 (base) x 1.18 (increased/reduced) = 5.90%"), its
    per-source tables, and the modifiers with their value, notes and where each comes
    from (item name, passive, gem, base, ...). Use it to answer "why is X this number"
    and "where does X come from".

    `stat` is a PoB stat name as get_stats returns it (Life, FireResist, CritChance,
    TotalDPS, AverageDamage, ...); rows that show that stat or read its modifiers come
    first. Plain words ("crit chance", "fire resist") match the Calcs tab's row labels
    instead. Without a match (or with no `stat`) `available` lists the rows the Calcs tab
    shows, with the stat names each one uses. `minion` explains the minion's numbers.
    `limit` caps the rows, `max_rows` the lines of each table (`total_rows` gives the full
    count).

    The Calcs tab explains the skill selected in that tab (`calcs_skill`), which can
    differ from the main skill of the sidebar (`main_skill`). The build is not changed.
    """
    def run() -> Dict[str, Any]:
        answer = _request("look_breakdown", stat=stat, minion=minion, limit=limit, max_rows=max_rows)
        answer["source"] = "Path of Building"
        if answer.get("calcs_skill") and answer.get("main_skill") and answer["calcs_skill"] != answer["main_skill"]:
            answer["note"] = (f"PoB's Calcs tab shows {answer['calcs_skill']}, the sidebar's main skill is "
                              f"{answer['main_skill']}; skill numbers here are for {answer['calcs_skill']}")
        if not answer.get("rows"):
            answer["note"] = (f"PoB's Calcs tab shows no row for {stat!r}; " if stat else "") + \
                "pick a row from `available` and pass one of its stat names"
        return _clean(answer)
    return _safe(run)


#: PoB's own enemy presets of the Configuration tab (the "Is the enemy a Boss?" list)
SCENARIOS = {
    "mapping": {"enemyIsBoss": "None"},
    "boss": {"enemyIsBoss": "Boss"},
    "pinnacle": {"enemyIsBoss": "Pinnacle"},
    "uber": {"enemyIsBoss": "Uber"},
}


@mcp.tool()
def evaluate_scenarios(scenarios: Optional[Dict[str, Dict[str, Any]]] = None,
                       fields: Optional[List[str]] = None) -> Dict[str, Any]:
    """PoB's numbers for the open build against different enemies, side by side. Each
    scenario is the Configuration options to measure with (checked like set_config);
    the build and its own configuration are not changed.

    Without `scenarios` it runs PoB's enemy presets: mapping (not a boss), boss,
    pinnacle and uber. A scenario may be any {"var": value} set, e.g.
    {"pinnacle, 84": {"enemyIsBoss": "Pinnacle", "enemyLevel": 84}}. `fields` are PoB stat
    names (default: the get_stats headline list). Returns the stats per scenario, and for
    each one how it differs from the first.
    """
    def run() -> Dict[str, Any]:
        chosen = scenarios or SCENARIOS
        keys = list(fields) if fields else list(HEADLINE)
        with Bridge(timeout=120.0) as bridge:
            xml = bridge.read()
            rows: Dict[str, Any] = {}
            for name, config in chosen.items():
                known = _request("look_config", vars=list(config), limit=200)
                options = {option["var"]: option for option in known.get("options", [])}
                unknown = [var for var in config if var not in options]
                if unknown:
                    raise ValueError(f"scenario {name!r}: PoB has no config option {', '.join(unknown)}; "
                                     "use list_config to find the var")
                settings = {var: _config_value(options[var], value) for var, value in config.items()}
                with WhatIf(xml, fields=keys, bridge=bridge, config=settings) as wi:
                    rows[name] = {"config": settings, "stats": _clean(dict(wi.base))}
        first = next(iter(rows.values()))["stats"]
        for index, row in enumerate(rows.values()):
            if index:
                row["vs_first"] = {k: {"after": v, "change": v - first[k]} for k, v in row["stats"].items()
                                   if k in first and v != first[k]}
        return {"source": "Path of Building", "scenarios": rows}
    return _safe(run)


@mcp.tool()
def audit_config(limit: int = 80) -> Dict[str, Any]:
    """What the open build's Configuration tab assumes: every option that differs from PoB's
    default (enemy type and level, charges, conditions, ...) with its
    value and default, grouped by section, so a number is not read without knowing what it
    was measured against. `enemy` lists the enemy options with the value PoB applies, also
    those still at their default (`is_default`); options PoB leaves empty are left out. The build is not changed."""
    def run() -> Dict[str, Any]:
        changed = _request("look_config", relevant_only=False, changed_only=True, limit=limit)
        enemy = _request("look_config", relevant_only=False, query="enemy", limit=200)
        sections: Dict[str, List[Dict[str, Any]]] = {}
        for option in changed.get("options", []):
            sections.setdefault(option.get("section") or "Other", []).append(
                {k: option[k] for k in ("var", "label", "value", "default") if k in option})
        return {"source": "Path of Building", "changed_total": changed.get("total", 0),
                "changed_by_section": sections,
                "enemy": [{"var": o["var"], "label": o["label"],
                           "value": o["value"] if o.get("value") is not None else o.get("default"),
                           "is_default": o.get("value") is None or o.get("value") == o.get("default")}
                          for o in enemy.get("options", []) if (o.get("section") or "").startswith("Enemy")
                          and (o.get("value") is not None or o.get("default") is not None)]}
    return _safe(run)


# ---------------------------------------------------------------------------
# advisor: one call, existing tools, PoB's numbers only
# ---------------------------------------------------------------------------


def _num(value: Any) -> str:
    """A PoB number for reading: no trailing zeros, at most 2 decimals."""
    if not isinstance(value, (int, float)):
        return str(value)
    return f"{value:,.2f}".rstrip("0").rstrip(".") if abs(value) < 1000 else f"{value:,.0f}"


def _moves(changes: Optional[Dict[str, Any]], skip: str = "", limit: int = 3, sign: int = 1) -> str:
    """'TotalEHP +115, Life -20': the biggest stat moves PoB reported (`sign` -1 reads a
    removal as what the removed thing gives)."""
    rows = [(k, sign * v.get("change")) for k, v in (changes or {}).items()
            if k != skip and isinstance(v, dict) and isinstance(v.get("change"), (int, float)) and v["change"]]
    rows.sort(key=lambda r: -abs(r[1]))
    return ", ".join(f"{k} {'+' if c > 0 else '-'}{_num(abs(c))}" for k, c in rows[:limit])


def _advice_gaps(out: Dict[str, Any]) -> List[Dict[str, Any]]:
    gaps = []
    for gap in out.get("gaps", []):
        row: Dict[str, Any] = {"gap": gap["gap"], "problem": gap["problem"]}
        modifier = gap.get("modifier") or {}
        if modifier.get("reachable") and modifier.get("line"):
            row["fix_with_gear"] = modifier["line"]
            moves = _moves(modifier.get("other_changes"))
            row["why"] = (f"PoB shows this as a problem; closing it with that modifier also moves {moves}"
                          if moves else "PoB shows this as a problem; closing it moves no other headline stat")
        else:
            row["why"] = "PoB shows this as a problem"
        passives = gap.get("passives") or []
        if passives:
            best = passives[0]
            row["fix_with_passives"] = {"name": best.get("name"), "points": best.get("points"),
                                        "allocate": best.get("allocate"), "after": best.get("after"),
                                        "closes": best.get("closes")}
            moves = _moves(best.get("other_changes"))
            if moves:
                row["fix_with_passives"]["also_moves"] = moves
        gaps.append(row)
    return gaps


def _advice_goals(metric: str) -> Dict[str, float]:
    """What 'weakest' means in the advisor: damage and survivability weigh the same."""
    return {metric: 1.0, "TotalEHP": 1.0} if metric != "TotalEHP" else {"TotalEHP": 1.0}


def _advice_why(row: Dict[str, Any], what: str) -> str:
    """PoB's own account of a ranked row: what the build loses without it."""
    loss = _moves(row.get("without"), sign=1)
    behind = len(row.get("also_removed") or [])
    tail = f" (with the {behind} passives behind it)" if behind else ""
    if loss:
        return f"PoB: without {what}{tail} the build changes by {loss}"
    return f"PoB: removing {what}{tail} changes none of the reported stats"


def _advice_items(top: int, metric: str, config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    goals = _advice_goals(metric)
    ranked = rank_items(config=config, verify=0, goals=goals)
    if "error" in ranked:
        return ranked
    weakest = [r["slot"] for r in ranked.get("results", [])[::-1][:top]]
    if not weakest:
        return {"weakest": []}
    checked = rank_items(slots=weakest, config=config, verify=len(weakest), goals=goals)
    if "error" in checked:
        return checked
    rows = []
    for r in sorted(checked["results"], key=lambda r: r["worth"]):
        verified = r.get("verified") or {}
        rows.append({"slot": r["slot"], "item": r.get("item"), "worth": verified.get("worth", r["worth"]),
                     "why": _advice_why(r, "it"),
                     "checked_with_full_calculation": bool(verified.get("ok") and verified.get("matches"))})
    return {"weakest": rows}


def _advice_passives(top: int, metric: str, config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    ranked = rank_allocated(config=config, limit=top, verify=top, goals=_advice_goals(metric))
    if "error" in ranked:
        return ranked
    rows = []
    for r in ranked.get("results", []):
        verified = r.get("verified") or {}
        row: Dict[str, Any] = {"name": r["name"], "node": r["node"], "type": r["type"], "stats": r.get("stats"),
                               "worth": verified.get("worth", r["worth"]), "why": _advice_why(r, "it"),
                               "checked_with_full_calculation": bool(verified.get("ok") and verified.get("matches"))}
        if r.get("also_removed"):
            row["also_removed"] = len(r["also_removed"])
        rows.append(row)
    return {"least_valuable": rows}


@mcp.tool()
def analyze_build(metric: str = "CombinedDPS", top: int = 3, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """One-call report on the open build, made only of PoB's own numbers (it runs
    build_warnings, fix_gaps, rank_items, rank_allocated and evaluate_scenarios and
    condenses them; nothing is changed or saved):

    * `warnings`: PoB's red-badge lines and what is below its cap or over-reserved.
    * `gaps`: each problem with what closes it (the smallest modifier an item or rune must
      add, and the best unallocated passive path), each with `why`.
    * `weakest_items`: the `top` equipped items worth least, each re-checked with PoB's full
      calculation, with `why` (what the build loses without it).
    * `wasted_passives`: the `top` allocated passives worth least, with `why`; one that
      changes none of PoB's stats is a wasted point. `worth` for both is the weighted percent
      score of `metric` and TotalEHP lost without the thing (equal weights).
    * `scenarios`: `metric` and TotalEHP against PoB's mapping, boss, pinnacle and uber enemies.

    A part PoB could not answer shows under `could_not_answer` with the reason. About 20 to 40 s.
    Apply a fix with edit_build; measure alternatives with compare_options or optimize_build.
    """
    def run() -> Dict[str, Any]:
        if top < 1:
            raise ValueError("top is 1 or more")
        started = datetime.now()
        answer: Dict[str, Any] = {"source": "Path of Building", "metric": metric}
        failed: Dict[str, str] = {}

        def part(name: str, call, build) -> None:
            try:
                reply = call()
            except Exception as exc:  # noqa: BLE001 - one part failing must not drop the others
                failed[name] = f"{type(exc).__name__}: {exc}"
                return
            if isinstance(reply, dict) and "error" in reply:
                failed[name] = reply["error"]
                return
            answer.update(build(reply))

        part("warnings", build_warnings, lambda r: {"warnings": {
            "pob_lines": r.get("warnings", []), "attention": r.get("attention", [])}})
        part("gaps", lambda: fix_gaps(config=config), lambda r: {"gaps": _advice_gaps(r)})
        part("weakest_items", lambda: _advice_items(top, metric, config), lambda r: {
            "weakest_items": r["weakest"]})
        part("wasted_passives", lambda: _advice_passives(top, metric, config),
             lambda r: {"wasted_passives": r["least_valuable"]})

        def scenarios(reply: Dict[str, Any]) -> Dict[str, Any]:
            return {"scenarios": {name: {k: row["stats"][k] for k in (metric, "TotalEHP") if k in row["stats"]}
                                  for name, row in reply["scenarios"].items()}}
        part("scenarios", lambda: evaluate_scenarios(fields=list(dict.fromkeys([metric, "TotalEHP"]))), scenarios)
        if failed:
            answer["could_not_answer"] = failed
        answer["seconds"] = round((datetime.now() - started).total_seconds(), 1)
        return answer
    return _safe(run)


# ---------------------------------------------------------------------------
# sets (passive trees, item sets, skill sets, config sets, loadouts)
# ---------------------------------------------------------------------------


@mcp.tool()
def list_sets() -> Dict[str, Any]:
    """The open build's passive trees, item sets, skill sets and config sets, and which
    one is active in each. A tree also shows its class, ascendancy, tree version and the
    points it uses. `loadouts` are PoB's named loadouts (a tree, item set, skill set and
    config set that share a name); switch with switch_set."""
    return _look("set_list")


@mcp.tool()
def switch_set(tree: str = "", items: str = "", skills: str = "", config: str = "",
               loadout: str = "") -> Dict[str, Any]:
    """Make another passive tree, item set, skill set or config set of the open build the
    active one, as PoB's own dropdowns do, or switch a whole loadout. Give a name (exact,
    or a part that matches one set) or the id from list_sets. Several can be given at once.

    Returns the lists again and PoB's headline numbers for the build as it is now. The
    switch changes the open build only; save_build writes it. Switch back the same way.
    """
    def run() -> Dict[str, Any]:
        _guard()
        wanted = {key: value for key, value in (("tree", tree), ("items", items), ("skills", skills),
                                                ("config", config), ("loadout", loadout)) if value != ""}
        answer = _request("set_switch", **wanted)
        answer["stats"] = _calc(_open_xml())["stats"]
        return answer
    return _safe(run)


# ---------------------------------------------------------------------------
# config (PoB's Configuration tab of the open build)
# ---------------------------------------------------------------------------


@mcp.tool()
def list_config(query: str = "", relevant_only: bool = True, changed_only: bool = False,
                limit: int = 60) -> Dict[str, Any]:
    """The open build's Configuration options as PoB lists them: enemy (boss, level,
    resistances), charges, conditions ("always moving", "on full life"), ... (quest rewards
    are passives on the tree since PoB 0.27: build_warnings lists them)

    Each has var (pass it to set_config), label, section, value, default and, for lists,
    the options. relevant_only keeps what PoB shows for this build; changed_only keeps
    options that differ from the default.
    """
    return _look("look_config", query=query, relevant_only=relevant_only, changed_only=changed_only, limit=limit)


def _config_value(option: Dict[str, Any], value: Any) -> Any:
    kind = option.get("type")
    if kind == "check":
        if isinstance(value, str):
            if value.lower() not in ("true", "false", "yes", "no", "on", "off", "1", "0"):
                raise ValueError(f"{option['var']} is a tick box: give true or false")
            return value.lower() in ("true", "yes", "on", "1")
        return bool(value)
    if kind == "list":
        for entry in option.get("options") or []:
            if value == entry["value"] or str(value).lower() in (str(entry["value"]).lower(), entry["label"].lower()):
                return entry["value"]
        choices = ", ".join(f"{e['label']} ({e['value']})" for e in option.get("options") or [])
        raise ValueError(f"{option['var']} has no option {value!r}; choose one of: {choices}")
    if kind in ("count", "integer", "countAllowZero", "float"):
        number = float(value)
        return int(number) if number.is_integer() else number
    return value


@mcp.tool()
def set_config(settings: Dict[str, Any], save: bool = False) -> Dict[str, Any]:
    """Change Configuration options of the open build, e.g.
    {"enemyIsBoss": "Uber", "conditionMoving": true, "conditionFullLife": true}.

    Keys are vars from list_config; list options take their value or label. Returns
    PoB's numbers before and after. Not written to disk unless save=true.
    """
    def changes() -> List[Dict[str, Any]]:
        known = _request("look_config", vars=list(settings), limit=200)
        options = {option["var"]: option for option in known.get("options", [])}
        unknown = [var for var in settings if var not in options]
        if unknown:
            raise ValueError(f"PoB has no config option {', '.join(unknown)}; use list_config to find the var")
        return [{"type": "config", "name": var, "value": _config_value(options[var], value)}
                for var, value in settings.items()]
    prepared = _safe(lambda: {"changes": changes()})
    if "error" in prepared:
        return prepared
    return edit_build(prepared["changes"], save=save)


def run(transport: str = "stdio", port: int = 49572) -> None:
    if transport == "stdio":
        mcp.run("stdio")
    else:
        mcp.run(transport, host="127.0.0.1", port=port)  # type: ignore[arg-type]
