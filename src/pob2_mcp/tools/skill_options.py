"""The choices of a skill (part, stages, minion and its skill): read from PoB, set by name.

PoB decides what can be chosen: ``lua/skills.lua`` loads the build with the changes made so
far as a hidden copy and lists what PoB's own dropdowns would offer.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .. import live_gems
from ..api import Build
from ..live_validate import gem_catalogue, resolve_gem
from . import common

#: keys of a gem change that choose something for the gem's skill
CHOICES = ("minion", "minion_skill", "minion_part", "part", "stages", "count")

#: the two gems whose name in PoB depends on the monster chosen, by the skill they grant
_MONSTER_GEMS = (
    (re.compile(r"(?:(?:summon|raise) )?spectre\s*(?::\s*(.*))?$", re.IGNORECASE), "SummonSpectrePlayer"),
    (re.compile(r"(?:(?:tamed|summon) )?companion\s*(?::\s*(.*))?$", re.IGNORECASE), "SummonBeastPlayer"),
)


def gem_record(bridge: Any, change: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """PoB's record of the gem a change names, and the change, with the monster of a
    "Spectre: <name>" or "Companion: <name>" as its minion."""
    name = change["name"]
    for pattern, skill_id in _MONSTER_GEMS:
        match = pattern.match(str(name).strip())
        if not match:
            continue
        record = next((r for r in gem_catalogue(bridge) if r.get("skill_id") == skill_id), None)
        if record is None:
            break
        monster = (match.group(1) or "").strip()
        if monster and monster != "{0}" and change.get("minion") is None:
            change = {**change, "minion": monster}
        return record, change
    return resolve_gem(bridge, name), change


def read(bridge: Any, xml: str, group: int = 0, gem: int = 0) -> List[Dict[str, Any]]:
    """What PoB offers for the skills of a build (one group, or all)."""
    params = {key: value for key, value in (("group", group), ("gem", gem)) if value}
    return bridge.request("skill_options", timeout=60.0, xml=xml, **params).get("groups") or []


def _group_options(build: Build, group: int, bridge: Any, gem: int = 0) -> Dict[str, Any]:
    if bridge is None:
        raise ValueError("choosing a skill's options needs Path of Building running")
    groups = live_gems.read_skill_groups(build)["groups"]
    if not 1 <= group <= len(groups):
        raise ValueError(f"no skill group {group}: this build has {len(groups)} (1-based)")
    options = read(bridge, build.to_xml(), group, gem)[0]
    ours = [g.get("skill_id") for g in groups[group - 1]["gems"]]
    theirs = options.get("gems") or []
    if len(ours) != len(theirs) or any(a and b and a != b for a, b in zip(ours, theirs)):
        raise ValueError(f"PoB renumbers the skill groups after the earlier changes, so group {group} is another one "
                         "there; make this change in an edit of its own")
    return options


def _pick(names: List[str], wanted: Any, what: str) -> int:
    """1-based place of `wanted` (a number, a name, or part of one name) in PoB's list."""
    listed = ", ".join(f"{i}: {name}" for i, name in enumerate(names, 1))
    text = str(wanted).strip().lower()
    if text.isdigit():
        if 1 <= int(text) <= len(names):
            return int(text)
        raise ValueError(f"there is no {what} {text}; PoB offers {listed}")
    lowered = [name.strip().lower() for name in names]
    match = [i for i, name in enumerate(lowered, 1) if name == text]
    match = match or [i for i, name in enumerate(lowered, 1) if text and text in name]
    if len(match) != 1:
        raise ValueError(f"{'several' if match else 'no'} {what} match{'' if match else 'es'} {wanted!r}; "
                         f"PoB offers {listed}" + (" (give the number)" if match else ""))
    return match[0]


def group_skill(build: Build, group: int, wanted: Any, bridge: Optional[Any]) -> int:
    """The place of a skill in a group's own skill list."""
    skills = _group_options(build, group, bridge).get("skills") or []
    if not skills:
        raise ValueError(f"PoB finds no active skill in group {group}")
    return skills[_pick([s["name"] for s in skills], wanted, "skill") - 1]["index"]


def choose(build: Build, group: int, index: int, change: Dict[str, Any], bridge: Optional[Any]) -> Dict[str, Any]:
    """Set the choices named in a gem change; returns what was chosen, by PoB's names."""
    wanted = {key: change[key] for key in CHOICES if change.get(key) is not None}
    chosen: Dict[str, Any] = {}
    if "count" in wanted:
        live_gems.set_gem_values(build, group, index, count=wanted.pop("count"))
        chosen["count"] = change["count"]
    if not wanted:
        return chosen
    skills = _gem_skills(build, group, index, bridge)
    if "minion" in wanted:
        chosen["minion"] = _choose_minion(build, group, index, skills, wanted.pop("minion"), bridge)
        if wanted:  # another minion has other skills
            skills = _gem_skills(build, group, index, bridge)
    if "minion_skill" in wanted:
        skill = _having(skills, "minion_skills", "minion whose skill can be chosen")[0]
        place = _pick(skill["minion_skills"], wanted["minion_skill"], "minion skill")
        live_gems.set_gem_values(build, group, index, minion_skill=place)
        chosen["minion_skill"] = skill["minion_skills"][place - 1]
        if "minion_part" in wanted:  # another skill has other parts
            skills = _gem_skills(build, group, index, bridge)
    if "minion_part" in wanted:
        skill = _having(skills, "minion_parts", "minion skill with parts to choose from")[0]
        place = _pick(skill["minion_parts"], wanted["minion_part"], "part of the minion's skill")
        live_gems.set_gem_minion_part(build, group, index, skill["effect_id"], int(skill.get("minion_skill") or 1), place)
        chosen["minion_part"] = skill["minion_parts"][place - 1]
    if "part" in wanted:
        chosen["part"] = _choose_part(build, group, index, skills, wanted["part"])
    if "stages" in wanted:
        skill = _having(skills, "stages", "stages")[0]
        stages = str(wanted["stages"]).strip()
        if not stages.isdigit() or int(stages) < 1:
            raise ValueError("stages must be a whole number from 1")
        live_gems.set_gem_values(build, group, index, stages=int(stages))
        chosen["stages"] = int(stages)
        most = skill.get("max_stages")
        if most and int(stages) > most:
            chosen["note"] = f"PoB counts at most {most:g} stages for {skill['name']}"
    return chosen


def _gem_skills(build: Build, group: int, index: int, bridge: Optional[Any]) -> List[Dict[str, Any]]:
    """The active skills of one gem, the one shown for the group first."""
    options = _group_options(build, group, bridge, gem=index)
    skills = [s for s in options.get("skills") or [] if s.get("gem") == index]
    if not skills:
        raise ValueError(f"gem {index} in group {group} has no active skill in PoB, so there is nothing to choose")
    return sorted(skills, key=lambda s: not s.get("selected"))


def _having(skills: List[Dict[str, Any]], key: str, what: str) -> List[Dict[str, Any]]:
    found = [s for s in skills if s.get(key)]
    if not found:
        raise ValueError(f"{skills[0]['name']} has no {what} in PoB")
    return found


def _choose_part(build: Build, group: int, index: int, skills: List[Dict[str, Any]], wanted: Any) -> str:
    error: Optional[ValueError] = None
    for skill in _having(skills, "parts", "parts to choose from"):
        try:
            place = _pick(skill["parts"], wanted, "part")
        except ValueError as exc:
            error = error or exc
            continue
        live_gems.set_gem_part(build, group, index, skill["effect_id"], place)
        return skill["parts"][place - 1]
    raise error  # type: ignore[misc] - _having gives at least one skill


def _choose_minion(build: Build, group: int, index: int, skills: List[Dict[str, Any]], wanted: Any,
                   bridge: Any) -> Dict[str, str]:
    skill = next((s for s in skills if s.get("library")), None)
    if skill:
        library = skill["library"]
        minion = bridge.request("skill_monster", name=str(wanted), library=library,
                                known=live_gems.library_ids(build, library))["monster"]
        live_gems.set_gem_minion(build, group, index, minion, library)
        return minion
    minions = _having(skills, "minions", "minion to choose")[0]["minions"]
    ids = [m["id"] for m in minions]
    place = ids.index(wanted) + 1 if wanted in ids else _pick([m["name"] for m in minions], wanted, "minion")
    live_gems.set_gem_minion(build, group, index, minions[place - 1])
    return minions[place - 1]
