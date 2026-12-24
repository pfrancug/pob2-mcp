"""Applying a list of ``edit_build`` changes to a build."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .. import item_labels, live_edit, live_gems
from ..api import Build
from . import common, skill_options


def _apply_changes(build: Build, changes: List[Dict[str, Any]], bridge: Optional[common.Bridge] = None) -> List[Any]:
    """Apply change dicts to a parsed build (in memory). See edit_build for the shapes."""
    done: List[Any] = []
    for change in changes:
        kind = change.get("type")
        if kind == "item":
            lookup = item_labels.pob_lookup(bridge) if bridge is not None else None
            result = live_edit.set_item(build, change["slot"], common._item_text(change["text"]), lookup)
            if bridge is not None:
                text = common._item_text(build.items.get_item(change["slot"]).raw_text)
                result.update(item_labels.unread(bridge, [text])[0])
            done.append(result)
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
            gem, change = skill_options.gem_record(bridge, change)
            options = {"level": change.get("level"), "quality": change.get("quality")}
            if kind == "add_gem":
                result = live_gems.add_gem(build, int(change["group"]), gem, position=change.get("position"),
                                           enabled=_flag(change, "enabled"), **options)
                index = result["added"]
            else:
                index = int(change["index"])
                result = live_gems.replace_gem(build, int(change["group"]), index, gem, **options)
            result.update(skill_options.choose(build, int(change["group"]), index, change, bridge))
            done.append(result)
        elif kind == "remove_gem":
            done.append(live_gems.remove_gem(build, int(change["group"]), int(change["index"])))
        elif kind == "set_gem":
            done.append(_set_gem(build, change, bridge))
        elif kind == "add_group":
            done.append(_add_group(build, change, bridge))
        elif kind == "remove_group":
            done.append(live_gems.remove_group(build, int(change["group"])))
        elif kind == "set_group":
            done.append(_set_group(build, change, bridge))
        elif kind == "flask":
            active = _flag(change, "active")
            if active is None:
                raise ValueError('flask needs "active": true or false')
            done.append(live_edit.set_flask(build, change["slot"], active))
        elif kind == "main_group":
            done.append(live_gems.set_main_group(build, int(change["group"])))
        else:
            raise ValueError(f"unknown change type {kind!r}")
    return done


def _flag(change: Dict[str, Any], key: str) -> Optional[bool]:
    """A change's true/false value, None when it is left out."""
    value = change.get(key)
    if value is None or isinstance(value, bool):
        return value
    if str(value).strip().lower() in ("true", "false"):
        return str(value).strip().lower() == "true"
    raise ValueError(f"{key} must be true or false")


def _set_gem(build: Build, change: Dict[str, Any], bridge: Optional[common.Bridge]) -> Dict[str, Any]:
    group, index = int(change["group"]), int(change["index"])
    plain = {"level": change.get("level"), "quality": change.get("quality"), "enabled": _flag(change, "enabled")}
    chooses = any(change.get(key) is not None for key in skill_options.CHOICES)
    result: Dict[str, Any] = {"field": f"skill_group[{group}].gem[{index}]"}
    if not chooses or any(value is not None for value in plain.values()):
        result = live_gems.set_gem(build, group, index, **plain)
    result.update(skill_options.choose(build, group, index, change, bridge))
    return result


def _set_group(build: Build, change: Dict[str, Any], bridge: Optional[common.Bridge]) -> Dict[str, Any]:
    group = int(change["group"])
    skill = change.get("skill")
    if skill is not None:
        skill = skill_options.group_skill(build, group, skill, bridge)
    return live_gems.set_group(build, group, label=change.get("label"), enabled=_flag(change, "enabled"),
                               full_dps=_flag(change, "full_dps"), count=change.get("count"), skill=skill)


def _add_group(build: Build, change: Dict[str, Any], bridge: Optional[common.Bridge]) -> Dict[str, Any]:
    """Add a skill group with its gems (names, or {"name", "level", "quality", "enabled"})."""
    gems = change.get("gems") or []
    if not isinstance(gems, list):
        raise ValueError('add_group takes gems as a list: ["Spark", {"name": "...", "level": 18}]')
    if gems and bridge is None:
        raise ValueError("gem changes need Path of Building running")
    done = live_gems.create_group(build, change.get("label"), enabled=_flag(change, "enabled") is not False)
    done["gems"] = []
    for entry in gems:
        entry = {"name": entry} if isinstance(entry, str) else entry
        record, entry = skill_options.gem_record(bridge, entry)
        gem = live_gems.add_gem(build, done["added"], record, level=entry.get("level"),
                                quality=entry.get("quality"), enabled=_flag(entry, "enabled"))
        chosen = skill_options.choose(build, done["added"], gem["added"], entry, bridge)
        done["gems"].append({"name": gem["name"], **chosen} if chosen else gem["name"])
    if _flag(change, "full_dps"):
        live_gems.set_group(build, done["added"], full_dps=True)
        done["full_dps"] = True
    if _flag(change, "main"):
        done["main_group"] = live_gems.set_main_group(build, done["added"])["new"]
    return done


def _special_passives(bridge: common.Bridge) -> Dict[str, Any]:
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


def _weapon_set_info(bridge: common.Bridge, nodes: List[int], weapon_set: int) -> Dict[int, Dict[str, Any]]:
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


def _allocate_weapon_set(build: Build, nodes: List[int], weapon_set: int, bridge: common.Bridge) -> Dict[str, Any]:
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


def _move_weapon_set(build: Build, nodes: List[int], target: int, bridge: common.Bridge) -> Dict[str, Any]:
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


_ATTRIBUTES = {"strength": "Strength", "dexterity": "Dexterity", "intelligence": "Intelligence",
               "str": "Strength", "dex": "Dexterity", "int": "Intelligence"}
