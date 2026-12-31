"""Applying a list of ``edit_build`` changes to a build, and changing a saved build's file."""

from __future__ import annotations

import os
import threading
import uuid
import xml.etree.ElementTree as ElementTree
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from xml.parsers import expat

from .. import background, item_labels, live_edit, live_gems, undo
from ..api import Build
from ..live import LiveSession, backup_build_file
from . import common, skill_options

#: makes a change in the hidden PoB, which holds the file's build, given the session and the
#: file's text. Returns the changed document (None when PoB itself was asked to change its
#: build), the answer, and a function for the part of the answer read from the changed build
SavedChange = Callable[[LiveSession, str], Tuple[Optional[Build], Dict[str, Any], Callable[[], Dict[str, Any]]]]


def _apply_changes(build: Build, changes: List[Dict[str, Any]], bridge: Optional[common.Bridge] = None) -> List[Any]:
    """Apply change dicts to a parsed build (in memory). See edit_build for the shapes."""
    done: List[Any] = []
    for number, change in enumerate(changes, start=1):
        if not isinstance(change, dict):
            raise ValueError(f'change {number} must look like {{"type": "level", "value": 90}}, not {change!r}')
        try:
            done.append(_apply_change(build, change, bridge))
        except KeyError as exc:
            if exc.args and exc.args[0] in _FIELDS and exc.args[0] not in change:
                raise ValueError(f'change {number} ({change.get("type")}) needs "{exc.args[0]}"') from exc
            raise
    return done


#: the fields a change cannot do without, depending on its type
_FIELDS = ("slot", "text", "item_id", "value", "name", "nodes", "group", "index")


def _apply_change(build: Build, change: Dict[str, Any], bridge: Optional[common.Bridge]) -> Any:
    kind = change.get("type")
    if kind == "item":
        lookup = item_labels.pob_lookup(bridge) if bridge is not None else None
        result = live_edit.set_item(build, change["slot"], common._item_text(change["text"]), lookup)
        if bridge is not None:
            text = common._item_text(build.items.get_item(change["slot"]).raw_text)
            result.update(item_labels.unread(bridge, [text])[0])
        return result
    elif kind == "equip":
        return live_edit.equip_item(build, change["slot"], change["item_id"])
    elif kind == "remove_item":
        return live_edit.remove_item(build, change["slot"])
    elif kind == "level":
        return live_edit.set_level(build, int(change["value"]))
    elif kind == "config":
        _known_option(bridge, change)
        return live_edit.set_config(build, change["name"], change["value"])
    elif kind == "deallocate":
        nodes = [int(n) for n in change["nodes"]]
        return {kind: [n for n in nodes if build.deallocate(n)]}
    elif kind == "allocate":
        nodes = [int(n) for n in change["nodes"]]
        weapon_set = _weapon_set_number(change.get("weapon_set"))
        if weapon_set:
            if bridge is None:
                raise ValueError("weapon-set passives need Path of Building running")
            return _allocate_weapon_set(build, nodes, weapon_set, bridge)
        else:
            if bridge is not None:
                _refuse_weapon_set_only(nodes, _special_passives(bridge))
            return {kind: [n for n in nodes if build.allocate(n)]}
    elif kind == "weapon_set":
        if bridge is None:
            raise ValueError("weapon-set passives need Path of Building running")
        target = change.get("weapon_set")
        if target is None:
            raise ValueError('weapon_set needs "weapon_set": 1, 2 or 3 (0 moves passives back to the main tree)')
        return _move_weapon_set(build, [int(n) for n in change["nodes"]], int(target), bridge)
    elif kind == "choose":
        if bridge is None:
            raise ValueError("choosing a passive's option needs Path of Building running")
        return {"choose": _choose_options(build, change.get("nodes"), _special_passives(bridge))}
    elif kind == "quest_rewards":
        if bridge is None:
            raise ValueError("quest reward passives need Path of Building running")
        return _take_quest_rewards(build, _special_passives(bridge))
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
        return {"attributes": chosen}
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
        return result
    elif kind == "remove_gem":
        return live_gems.remove_gem(build, int(change["group"]), int(change["index"]))
    elif kind == "set_gem":
        return _set_gem(build, change, bridge)
    elif kind == "add_group":
        return _add_group(build, change, bridge)
    elif kind == "remove_group":
        return live_gems.remove_group(build, int(change["group"]))
    elif kind == "set_group":
        return _set_group(build, change, bridge)
    elif kind == "flask":
        active = _flag(change, "active")
        if active is None:
            raise ValueError('flask needs "active": true or false')
        return live_edit.set_flask(build, change["slot"], active)
    elif kind == "main_group":
        return live_gems.set_main_group(build, int(change["group"]))
    else:
        raise ValueError(f"unknown change type {kind!r}")


def _known_option(bridge: Optional[common.Bridge], change: Dict[str, Any]) -> None:
    """PoB takes any config name and ignores those it does not know: refuse them instead. Taking a
    stray one out (null) is fine."""
    name = change["name"]
    if bridge is None or change["value"] is None or name in live_edit.CUSTOM_MODS:
        return
    if not bridge.request("look_config", vars=[name], limit=200).get("options"):
        raise ValueError(f"PoB has no config option {name}; use list_config to find it")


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
        if not isinstance(entry, dict) or not entry.get("name"):
            raise ValueError('each gem of add_group is a name, or {"name": "...", "level": 18}')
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


# ---------------------------------------------------------------------------
# a saved build that is not open
# ---------------------------------------------------------------------------
_writing = threading.Lock()


def edit_saved(build: str, changes: Any, change: SavedChange, expected_build: str = "",
               check: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Change a saved build without opening it on screen. The hidden PoB makes the change and
    loads and calculates the very text that is to be the file; only then the file is written,
    once, with a backup and an undo step. There is no way around the hidden PoB: without it
    nothing is changed. PoB on screen is not touched, so its version guard has no say here (the
    hidden PoB checks its own version).

    What is written is the file's own text with the change in it. PoB would write every line
    anew (attributes in another order, and without what it cannot read), so only what PoB itself
    has to write is taken from it: see ``_as_pob_writes``. Where PoB reads other skill groups or
    passives than the file has, PoB's are used: every tool numbers them as PoB does.

    `check` gets the file's text first and raises when the change is not meant for it."""
    todo: Dict[str, Any] = {}

    def measure() -> Dict[str, Any]:
        place, file, old = _saved_file()
        document, crlf = _text(old)
        if check is not None:
            check(document)
        session = LiveSession(background.bridge())
        before = session.read_xml()
        differs = _read_differently(document, before)
        if differs:  # Build: it says which group is the main one
            document = _as_pob_writes(document, document, before, only=(), always=("Build", *differs))
        edited, answer, finish = change(session, document)
        if edited is not None:
            text = edited.to_xml()  # now: reading a build (fingerprint) may add the sets a sparse file leaves out
            with _holding(place, text):
                session.bridge = background.bridge()
                notes = session._verify_live(live_edit.fingerprint(edited), ("level", "class", "config_inputs"))
                if notes:
                    answer["notes"] = notes
                after = session.read_xml()
            new = _as_pob_writes(_with_tree_link(text, before, after), before, after, only=("Build",),
                                 always=_read_differently(text, after))
        else:
            new = _as_pob_writes(document, before, session.read_xml())
        with _holding(place, new):
            session.bridge = background.bridge()
            answer.update(finish())
        todo.update(file=file, old=old, new=(new.replace("\n", "\r\n") if crlf else new).encode("utf-8"),
                    same=new == document, label=place.label)
        return answer

    answer = background.run(measure, build, expected_build)
    file, label = todo["file"], todo["label"]
    answer.update(build=label, saved=True, path=label)
    if todo["same"]:
        answer["note"] = "the file already was like that, so it was not written"
        return answer
    answer["backup"] = _write_file(file, todo["old"], todo["new"])
    try:
        step = undo.push_file(file, todo["old"], todo["new"], name=label, changes=changes)
        answer["undo"] = f'undo_edit(build="{label}") restores the file as it was (step {step})'
    except OSError as exc:  # the file is written: say so instead of looking like a failed edit
        answer["undo"] = f"no undo step could be kept ({exc}); the backup has the file as it was"
    return answer


def undo_saved(build: str, expected_build: str = "") -> Dict[str, Any]:
    """Give a saved build's file the bytes it had before its last edit."""
    todo: Dict[str, Any] = {}

    def measure() -> Dict[str, Any]:
        place, file, now = _saved_file()
        step = undo.peek_file(file)
        if step is None:
            raise ValueError(f'nothing to undo for "{place.label}": no edit of this file is kept')
        if undo.digest(now) != step["after"]:
            raise ValueError(f'"{place.label}" was changed since that edit, so it was not undone; the backups folder '
                             "has the file as it was before the edit")
        before = common._calc(common._open_xml())["stats"]
        old = step["xml"].encode("utf-8")
        with _holding(place, _text(old)[0]):
            stats = common._delta(before, common._calc(common._open_xml())["stats"])
        todo.update(file=file, now=now, old=old, label=place.label)
        return {"undone": step.get("changes"), "stats": stats}

    answer = background.run(measure, build, expected_build)
    file = todo["file"]
    answer.update(build=todo["label"], saved=True, path=todo["label"],
                  backup=_write_file(file, todo["now"], todo["old"]))
    undo.pop_file(file)
    answer["steps_left"] = undo.count_file(file)
    return answer


def _holding(place: background.Place, xml: str) -> Any:
    """A block in which the hidden PoB has `xml` as its open build, under the same name and file."""
    return background._at(background._keyed(replace(place, xml=xml)))


def _saved_file() -> Tuple[background.Place, Path, bytes]:
    """The place a call about a saved build runs in, with its file and the file's bytes."""
    place = background.bridge().place
    file = Path(place.file or "").resolve()
    _not_on_screen(file, place.label or file.name)
    data = file.read_bytes()
    if _text(data)[0].replace("\r", "\n") != place.xml:
        raise ValueError(f'"{place.label}" is being changed by something else; nothing was written, try again')
    return place, file, data


def _text(data: bytes) -> Tuple[str, bool]:
    """A build file's text with plain line ends, and whether the file has Windows ones, as PoB writes."""
    text = data.decode("utf-8")
    return text.replace("\r\n", "\n"), "\r\n" in text


def _not_on_screen(file: Path, label: str) -> None:
    """Refuse the file of the build open in PoB: its next save there would undo the change."""
    opened = common.live_request("info").get("file")
    if opened and os.path.normcase(str(Path(opened).resolve())).casefold() == os.path.normcase(str(file)).casefold():
        raise ValueError(f'"{label}" is the build open in Path of Building, so its file was not changed; leave out '
                         "build to change the open build (and save_build to write it)")


def _write_file(file: Path, old: bytes, new: bytes) -> str:
    """Replace a build file, after a backup, unless it is no longer the `old` one. Returns the backup's path."""
    with _writing:
        _not_on_screen(file, file.name)
        backup = backup_build_file(file)
        temp = file.with_name(f"{file.name}.{uuid.uuid4().hex[:8]}.tmp")  # PoB lists only .xml files
        try:
            with temp.open("xb") as out:
                out.write(new)
                out.flush()
                os.fsync(out.fileno())
            if file.read_bytes() != old:
                raise RuntimeError(f'"{file.name}" was changed by something else meanwhile; nothing was written')
            os.replace(temp, file)
        finally:
            temp.unlink(missing_ok=True)
    return str(backup)


def _with_tree_link(document: str, before: str, after: str) -> str:
    """The tree also stands in the file as a link, which only PoB can make: when the change gave
    it a new one, `document` with that."""
    links = [Build.loads(xml).tree._active_spec_element().find("URL") for xml in (before, after)]
    if None in links or links[0].text == links[1].text:
        return document
    edited = Build.loads(document)
    mine = edited.tree._active_spec_element().find("URL")
    if mine is not None:
        mine.text = links[1].text
        edited._touch()
    return edited.to_xml()


def _read_differently(document: str, pob: str) -> Tuple[str, ...]:
    """The sections (Skills, Tree) in which PoB has other skill groups or passives than the
    document it loaded: it drops groups whose item or passive is gone and passives that lost
    their connection, and adds the groups an item grants."""
    def groups(section: ElementTree.Element) -> Any:
        return [[(None if skill.get("source") in (None, "nil") else skill.get("source"), len(skill.findall("Gem")))
                 for skill in holder.findall("Skill")] for holder in section.findall("SkillSet") or [section]]

    def passives(section: ElementTree.Element) -> Any:
        return [{n for n in (spec.get("nodes") or "").split(",") if n} for spec in section.findall("Spec")]

    mine, theirs = (ElementTree.fromstring(xml.encode("utf-8")) for xml in (document, pob))
    out = []
    for tag, what in (("Skills", groups), ("Tree", passives)):
        section, read = mine.find(tag), theirs.find(tag)
        if read is not None and what(read) != (what(section) if section is not None else [[]]):
            out.append(tag)
    return tuple(out)


def _as_pob_writes(document: str, before: str, after: str, only: Optional[Tuple[str, ...]] = None,
                   always: Tuple[str, ...] = ()) -> str:
    """`document` with the sections (Build, Items, Tree, ...; or just those in `only`) that PoB
    writes with another content `after` the change than `before` it, in PoB's text. The Build
    section holds the numbers PoB stores with a build. The sections in `always` are taken from
    PoB in any case. All other sections keep every byte."""
    mine, new = _sections(document), _sections(after)
    was, now = ({e.tag: _content(e) for e in ElementTree.fromstring(xml.encode("utf-8"))} for xml in (before, after))
    data, pob = document.encode("utf-8"), after.encode("utf-8")
    changed = [tag for tag in new if was.get(tag) != now[tag] and (only is None or tag in only)
               or tag in always]
    twice = [tag for tag in changed if len(mine.get(tag, ())) > 1 or len(new[tag]) > 1]
    if twice:
        raise ValueError(f"the file has more than one {twice[0]} section, so this change was not written to it")
    out, at = [], 0
    for start, end, tag in sorted((*place, tag) for tag, places in mine.items() for place in places):
        if tag in changed:
            out += [data[at:start], pob[slice(*new[tag][0])]]
            at = end
    last = max((end for places in mine.values() for _, end in places), default=None)
    missing = [tag for tag in changed if tag not in mine]
    if missing and last is None:
        return after
    if missing:
        out += [data[at:last], *(b"\n\t" + pob[slice(*new[tag][0])] for tag in missing)]
        at = last
    return b"".join([*out, data[at:]]).decode("utf-8")


def _content(element: ElementTree.Element) -> Tuple[Any, ...]:
    """An element as plain data: PoB writes attributes in no fixed order."""
    return (element.tag, sorted(element.attrib.items()), (element.text or "").strip(),
            [_content(child) for child in element])


def _sections(xml: str) -> Dict[str, List[Tuple[int, int]]]:
    """Where the sections of each name stand in a build document (in its UTF-8 bytes)."""
    parser = expat.ParserCreate()
    found: List[Tuple[str, int, int]] = []
    depth, open_at, ended = 0, 0, None

    def event() -> None:  # a section ends where the next thing begins
        nonlocal ended
        if ended is not None:
            found.append((ended, open_at, parser.CurrentByteIndex))
            ended = None

    def start(_tag: str, _attributes: Any) -> None:
        nonlocal depth, open_at
        event()
        if depth == 1:
            open_at = parser.CurrentByteIndex
        depth += 1

    def end(tag: str) -> None:
        nonlocal depth, ended
        event()
        depth -= 1
        if depth == 1:
            ended = tag

    def other(*_: Any) -> None:
        event()

    parser.StartElementHandler, parser.EndElementHandler = start, end
    parser.CharacterDataHandler = parser.CommentHandler = parser.ProcessingInstructionHandler = other
    parser.Parse(xml.encode("utf-8"), True)
    places: Dict[str, List[Tuple[int, int]]] = {}
    for tag, begin, stop in found:
        places.setdefault(tag, []).append((begin, stop))
    return places
