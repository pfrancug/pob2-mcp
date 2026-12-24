"""Skill-group and gem primitives for the live-PoB path.

Pure XML manipulation on a parsed :class:`pob2_mcp.api.Build`; nothing here talks to
PoB or the network, so the same code runs in a dry run, a test, or right before
``LiveSession.push``.

The element shape matches what ``Classes/SkillsTab.lua`` reads and writes:

    <Skill enabled="true" includeInFullDPS="false" label="Group 1"
           set1="true" set2="true" set3="true"
           mainActiveSkill="1" mainActiveSkillCalcs="1">
      <Gem nameSpec="Fireball" skillId="FireballPlayer"
           gemId="Metadata/Items/Gem/SkillGemFireball" variantId="Fireball"
           level="20" quality="0" enabled="true" enableGlobal1="true"
           enableGlobal2="false" count="1" corrupted="false" corruptLevel="0"/>
    </Skill>

PoB resolves a gem by ``gemId`` (against ``data.gemsByGameId``) and falls back to
``skillId`` (against ``data.skills``); a gem that resolves to neither is dropped
silently, which is why callers must pass a *resolved* gem record (see
:func:`pob2_mcp.live_validate.resolve_gem`) rather than a bare name.

Indices are **1-based everywhere** (group 1 = first ``<Skill>``, gem 1 = first
``<Gem>`` in that group), matching how PoB talks about socket groups.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from lxml import etree

from .api import Build
from .exceptions import EditError, NotFoundError
from .xmlio import append_child, set_attribute

__all__ = [
    "read_skill_groups",
    "gem_element",
    "create_group",
    "remove_group",
    "set_group",
    "add_gem",
    "replace_gem",
    "remove_gem",
    "set_gem",
    "set_gem_part",
    "set_gem_minion",
    "set_gem_values",
    "set_main_group",
    "set_active_skill_set",
]

_SKILL_ATTR_DEFAULTS = {
    "enabled": "true",
    "includeInFullDPS": "false",
    "set1": "true",
    "set2": "true",
    "set3": "true",
    "mainActiveSkill": "1",
    "mainActiveSkillCalcs": "1",
}

_GEM_ATTR_DEFAULTS = {
    "quality": "0",
    "enabled": "true",
    "enableGlobal1": "true",
    "enableGlobal2": "false",
    "count": "1",
    "corrupted": "false",
    "corruptLevel": "0",
}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _touch(build: Build) -> None:
    build._touch()  # noqa: SLF001 - documented internal


def _skills_section(build: Build) -> etree._Element:
    return build.document.ensure_section("Skills")


def _skill_sets(build: Build) -> List[etree._Element]:
    return [child for child in _skills_section(build) if child.tag == "SkillSet"]


def _active_set(build: Build, create: bool = False) -> Optional[etree._Element]:
    section = _skills_section(build)
    active_id = section.get("activeSkillSet") or "1"
    sets = _skill_sets(build)
    for element in sets:
        if (element.get("id") or "") == active_id:
            return element
    if sets:
        return sets[0]
    if not create:
        return None
    element = append_child(section, etree.Element("SkillSet"))
    element.set("id", active_id)
    element.set("title", "Default")
    _touch(build)
    return element


def _groups(build: Build) -> List[etree._Element]:
    active = _active_set(build)
    if active is None:
        return []
    return _listed(active)


def _listed(skill_set: etree._Element) -> List[etree._Element]:
    """The groups PoB lists. It also stores, marked removed="true", the settings of groups
    whose item or passive is gone; those are not in its list and have no index."""
    return [child for child in skill_set if child.tag == "Skill" and child.get("removed") != "true"]


def _group_at(build: Build, group: int) -> etree._Element:
    groups = _groups(build)
    index = _check_index(group, len(groups), "skill group")
    return groups[index - 1]


def _gems(group_element: etree._Element) -> List[etree._Element]:
    return [child for child in group_element if child.tag == "Gem"]


def _gem_at(group_element: etree._Element, gem: int) -> etree._Element:
    gems = _gems(group_element)
    index = _check_index(gem, len(gems), "gem")
    return gems[index - 1]


def _check_index(value: Any, count: int, what: str) -> int:
    try:
        index = int(value)
    except (TypeError, ValueError):
        raise EditError(f"{what} index must be a whole number, got {value!r}") from None
    if index < 1 or index > count:
        raise NotFoundError(
            f"no {what} {index}: this build has {count} {what}(s) (indices are 1-based)"
        )
    return index


def _bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    return bool(value)


def _int_or_none(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# read
# ---------------------------------------------------------------------------


def _gem_dict(element: etree._Element, index: int) -> Dict[str, Any]:
    return {
        "index": index,
        "name": element.get("nameSpec") or "",
        "level": _int_or_none(element.get("level")),
        "quality": _int_or_none(element.get("quality")) or 0,
        "enabled": (element.get("enabled") or "true") == "true",
        "gem_id": element.get("gemId"),
        "variant_id": element.get("variantId"),
        "skill_id": element.get("skillId"),
        "corrupted": (element.get("corrupted") or "false") == "true",
        **_gem_options(element),
    }


def _gem_options(element: etree._Element) -> Dict[str, Any]:
    """What is chosen for a gem's skill, only where PoB stores a choice."""
    out: Dict[str, Any] = {}
    if element.get("skillMinion"):
        out["minion"] = element.get("skillMinion")
    for key, attribute in (("minion_skill", "skillMinionSkill"), ("stages", "skillStageCount")):
        value = _int_or_none(element.get(attribute))
        if value is not None:
            out[key] = value
    parts = {child.get("grantedEffect"): _int_or_none(child.get("index")) for child in element
             if child.tag == "StatSetIndex" and child.get("grantedEffect") != "index"}
    if any(part and part > 1 for part in parts.values()):
        out["parts"] = parts
    count = element.get("count")
    if count not in (None, "", "nil", "1"):
        out["count"] = float(count) if "." in count else int(count)
    return out


def read_skill_groups(build: Build) -> Dict[str, Any]:
    """Skill sets, their groups and every gem, as plain JSON-able data."""
    section = _skills_section(build)
    active_id = section.get("activeSkillSet") or "1"
    build_element = build.document.ensure_section("Build")
    main_group = _int_or_none(build_element.get("mainSocketGroup")) or 1

    sets_payload: List[Dict[str, Any]] = []
    for skill_set in _skill_sets(build):
        groups_payload: List[Dict[str, Any]] = []
        for group_index, group in enumerate(_listed(skill_set), start=1):
            gems = [_gem_dict(gem, position) for position, gem in enumerate(_gems(group), start=1)]
            groups_payload.append(
                {
                    "index": group_index,
                    "label": group.get("label") or "",
                    "enabled": (group.get("enabled") or "true") == "true",
                    "main": group_index == main_group,
                    "main_active_skill": _int_or_none(group.get("mainActiveSkill")) or 1,
                    "include_in_full_dps": (group.get("includeInFullDPS") or "false") == "true",
                    "gem_count": len(gems),
                    "gems": gems,
                    **({"source": group.get("source")} if group.get("source") else {}),
                }
            )
        sets_payload.append(
            {
                "id": skill_set.get("id"),
                "title": skill_set.get("title") or "",
                "active": (skill_set.get("id") or "") == active_id,
                "groups": groups_payload,
            }
        )

    active_groups = next((entry["groups"] for entry in sets_payload if entry["active"]), [])
    return {
        "active_skill_set": active_id,
        "main_socket_group": main_group,
        "skill_sets": sets_payload,
        "groups": active_groups,
        "gem_count": sum(group["gem_count"] for group in active_groups),
    }


# ---------------------------------------------------------------------------
# write
# ---------------------------------------------------------------------------


def gem_element(gem: Dict[str, Any], *, level: Optional[int] = None, quality: Optional[int] = None,
                enabled: Optional[bool] = None) -> etree._Element:
    """Build a ``<Gem>`` from a resolved gem record (see live_validate.resolve_gem)."""
    if not gem or not gem.get("gem_id"):
        raise EditError("gem record is missing its gemId; resolve the gem through PoB data first")

    element = etree.Element("Gem")
    element.set("nameSpec", str(gem.get("name") or gem.get("nameSpec") or ""))
    element.set("gemId", str(gem["gem_id"]))
    if gem.get("variant_id"):
        element.set("variantId", str(gem["variant_id"]))
    if gem.get("skill_id"):
        element.set("skillId", str(gem["skill_id"]))
    element.set("level", str(int(level if level is not None else gem.get("default_level") or gem.get("max_level") or 20)))
    element.set("quality", str(int(quality if quality is not None else 0)))
    element.set("enabled", "true" if _bool(enabled, True) else "false")
    for name, default in _GEM_ATTR_DEFAULTS.items():
        if name not in ("quality", "enabled"):
            element.set(name, default)
    return element


def create_group(build: Build, label: Optional[str] = None, *, enabled: bool = True) -> Dict[str, Any]:
    """Append a new socket group to the active skill set."""
    active = _active_set(build, create=True)
    assert active is not None
    group = etree.Element("Skill")
    for name, default in _SKILL_ATTR_DEFAULTS.items():
        group.set(name, default)
    group.set("enabled", "true" if enabled else "false")
    groups = _listed(active)
    group.set("label", label if label is not None else f"Group {len(groups) + 1}")
    append_child(active, group)
    _touch(build)
    index = len(groups) + 1
    return {"field": "skill_group", "added": index, "label": group.get("label")}


def _granted(group_element: etree._Element) -> bool:
    """True for a group PoB makes itself from an item, a passive or a default attack."""
    return bool(group_element.get("source"))


def remove_group(build: Build, group: int) -> Dict[str, Any]:
    """Delete a socket group; the main group and the Calcs tab's group keep pointing at the
    same skills, as in PoB's own list."""
    element = _group_at(build, group)
    if _granted(element):
        raise EditError(f"skill group {group} comes from an item, a passive or the weapon's default attack, so PoB "
                        "would put it back; switch it off instead (set_group with enabled false)")
    left = len(_groups(build)) - 1
    result = {"field": "skill_group", "removed": int(group), "label": element.get("label") or "",
              "gems": [gem.get("nameSpec") for gem in _gems(element)]}

    def shifted(index: int) -> int:
        return max(1, min(index - 1 if index > int(group) else index, left))

    build_element = build.document.ensure_section("Build")
    main = _int_or_none(build_element.get("mainSocketGroup")) or 1
    set_attribute(build_element, "mainSocketGroup", str(shifted(main)))
    calcs = build.document.section("Calcs")
    for entry in calcs if calcs is not None else ():
        if entry.tag == "Input" and entry.get("name") == "skill_number":
            entry.set("number", str(shifted(_int_or_none(entry.get("number")) or 1)))
    element.getparent().remove(element)
    if left and main == int(group):
        result["main_group"] = shifted(main)
        result["note"] = f"this was the main skill group; group {shifted(main)} is the main one now"
    _touch(build)
    return result


def set_group(build: Build, group: int, *, label: Optional[str] = None, enabled: Optional[bool] = None,
              full_dps: Optional[bool] = None, count: Optional[float] = None,
              skill: Optional[int] = None) -> Dict[str, Any]:
    """Rename a socket group, switch it on or off, count it in Full DPS or not, or choose
    which of its skills PoB shows (``skill``: its place in PoB's list, 1-based)."""
    if all(value is None for value in (label, enabled, full_dps, count, skill)):
        raise EditError("set_group needs at least one of label, enabled, full_dps, count, skill")
    element = _group_at(build, group)
    if count is not None and not _granted(element):
        raise EditError("only a group an item or passive grants has a count of its own; use set_gem with count")

    def state() -> Dict[str, Any]:
        now = {"label": element.get("label") or "", "enabled": (element.get("enabled") or "true") == "true"}
        if full_dps is not None:
            now["full_dps"] = element.get("includeInFullDPS") == "true"
        if count is not None:
            now["count"] = element.get("groupCount") or "1"
        if skill is not None:
            now["skill"] = _int_or_none(element.get("mainActiveSkill")) or 1
        return now

    before = state()
    if label is not None:
        element.set("label", str(label))
    if enabled is not None:
        element.set("enabled", "true" if enabled else "false")
    if full_dps is not None:
        element.set("includeInFullDPS", "true" if full_dps else "false")
    if count is not None:
        element.set("groupCount", _count_text(count))
    if skill is not None:
        element.set("mainActiveSkill", str(int(skill)))
        element.set("mainActiveSkillCalcs", str(int(skill)))
    result = {"field": f"skill_group[{group}]", "before": before, "after": state()}
    main = _int_or_none(build.document.ensure_section("Build").get("mainSocketGroup")) or 1
    if enabled is False and main == int(group):
        result["note"] = "this is the main skill group, which PoB calculates even when it is off; pick another main_group"
    _touch(build)
    return result


def add_gem(
    build: Build,
    group: int,
    gem: Dict[str, Any],
    *,
    level: Optional[int] = None,
    quality: Optional[int] = None,
    position: Optional[int] = None,
    enabled: Optional[bool] = None,
) -> Dict[str, Any]:
    """Insert a gem into a group; ``position`` is 1-based, append when omitted."""
    group_element = _group_at(build, group)
    element = gem_element(gem, level=level, quality=quality, enabled=enabled)
    gems = _gems(group_element)
    if position is None or position > len(gems):
        append_child(group_element, element)
        inserted = len(gems) + 1
    else:
        index = _check_index(position, max(len(gems), 1), "gem position")
        gems[index - 1].addprevious(element)
        inserted = index
    _touch(build)
    return {
        "field": f"skill_group[{group}].gem",
        "added": inserted,
        "name": element.get("nameSpec"),
        "group": group,
    }


def replace_gem(
    build: Build,
    group: int,
    index: int,
    gem: Dict[str, Any],
    *,
    level: Optional[int] = None,
    quality: Optional[int] = None,
) -> Dict[str, Any]:
    """Swap the gem in ``index`` for another, keeping its position."""
    group_element = _group_at(build, group)
    existing = _gem_at(group_element, index)
    old_name = existing.get("nameSpec")
    old_level = existing.get("level")
    element = gem_element(gem, level=level, quality=quality)
    existing.addprevious(element)
    group_element.remove(existing)
    _touch(build)
    return {
        "field": f"skill_group[{group}].gem[{index}]",
        "old": old_name,
        "new": element.get("nameSpec"),
        "level_before": _int_or_none(old_level),
        "level_after": _int_or_none(element.get("level")),
    }


def remove_gem(build: Build, group: int, index: int) -> Dict[str, Any]:
    group_element = _group_at(build, group)
    existing = _gem_at(group_element, index)
    name = existing.get("nameSpec")
    group_element.remove(existing)
    _touch(build)
    return {"field": f"skill_group[{group}].gem[{index}]", "removed": name, "group": group}


def set_gem(
    build: Build,
    group: int,
    index: int,
    *,
    level: Optional[int] = None,
    quality: Optional[int] = None,
    enabled: Optional[bool] = None,
) -> Dict[str, Any]:
    if level is None and quality is None and enabled is None:
        raise EditError("set_gem needs at least one of level, quality, enabled")
    group_element = _group_at(build, group)
    element = _gem_at(group_element, index)
    if _granted(group_element) and int(index) == 1:
        raise EditError(f"PoB sets the level, quality and state of the skill in group {group} itself, because an item, "
                        "a passive or a default attack grants it; switch the group off instead (set_group)")
    before = {
        "level": _int_or_none(element.get("level")),
        "quality": _int_or_none(element.get("quality")),
        "enabled": (element.get("enabled") or "true") == "true",
    }
    if level is not None:
        element.set("level", str(int(level)))
    if quality is not None:
        element.set("quality", str(int(quality)))
    if enabled is not None:
        element.set("enabled", "true" if enabled else "false")
    _touch(build)
    return {
        "field": f"skill_group[{group}].gem[{index}]",
        "name": element.get("nameSpec"),
        "before": before,
        "after": {
            "level": _int_or_none(element.get("level")),
            "quality": _int_or_none(element.get("quality")),
            "enabled": (element.get("enabled") or "true") == "true",
        },
    }


def _count_text(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise EditError(f"count must be a number, got {value!r}") from None
    if not 0 <= number < float("inf"):
        raise EditError("count cannot be negative or endless")
    return f"{number:g}"


# A gem's choices are stored twice, for the sidebar and for the Calcs tab. Both are set, so
# explain_stat (which reads the Calcs tab) explains the same choice the numbers use.


def set_gem_part(build: Build, group: int, index: int, effect_id: str, part: int) -> None:
    """Choose the part (PoB: stat set) of the skill *effect_id* of this gem."""
    element = _gem_at(_group_at(build, group), index)
    for tag in ("StatSetIndex", "StatSetCalcsIndex"):
        child = next((c for c in element if c.tag == tag and c.get("grantedEffect") == effect_id), None)
        if child is None:
            child = append_child(element, etree.Element(tag))
            child.set("grantedEffect", effect_id)
        child.set("index", str(int(part)))
    _touch(build)


def set_gem_minion(build: Build, group: int, index: int, minion: Dict[str, str],
                   library: Optional[str] = None) -> None:
    """Choose the minion ``{"id", "name"}``; with *library* ("spectre" or "beast") it is also
    put in the build's library of those, where PoB looks for it."""
    element = _gem_at(_group_at(build, group), index)
    if library:
        if minion["id"] not in library_ids(build, library):
            entry = append_child(build.document.ensure_section("Build"), etree.Element(_LIBRARY_TAGS[library]))
            entry.set("id", minion["id"])
        element.set("nameSpec", f"{'Spectre' if library == 'spectre' else 'Companion'}: {minion['name']}")
    if element.get("skillMinion") != minion["id"]:
        for attribute in ("skillMinionSkill", "skillMinionSkillCalcs"):  # the old minion's skill
            element.attrib.pop(attribute, None)
        for child in [c for c in element if c.tag in ("MinionSkillIndexLookup", "MinionSkillIndexLookupCalcs")]:
            element.remove(child)
    element.set("skillMinion", minion["id"])
    element.set("skillMinionCalcs", minion["id"])
    _touch(build)


_LIBRARY_TAGS = {"spectre": "Spectre", "beast": "BeastCompanion"}


def library_ids(build: Build, library: str) -> List[str]:
    """Ids in the build's spectre or beast library."""
    section = build.document.ensure_section("Build")
    return [child.get("id") or "" for child in section if child.tag == _LIBRARY_TAGS[library]]


def set_gem_values(build: Build, group: int, index: int, *, stages: Optional[int] = None,
                   minion_skill: Optional[int] = None, count: Optional[float] = None) -> None:
    """Set a gem's stage count, its minion's skill (1-based) or its count."""
    group_element = _group_at(build, group)
    element = _gem_at(group_element, index)
    if count is not None:
        if _granted(group_element) and int(index) == 1:
            raise EditError(f"PoB counts the skill in group {group} per group; use set_group with count")
        element.set("count", _count_text(count))
    for attribute, value in (("skillStageCount", stages), ("skillMinionSkill", minion_skill)):
        if value is not None:
            element.set(attribute, str(int(value)))
            element.set(attribute + "Calcs", str(int(value)))
    _touch(build)


def set_gem_minion_part(build: Build, group: int, index: int, effect_id: str, skill: int, part: int) -> None:
    """Choose the part (PoB: stat set) of skill *skill* (1-based) of this gem's minion."""
    element = _gem_at(_group_at(build, group), index)
    for tag in ("MinionSkillIndexLookup", "MinionSkillIndexLookupCalcs"):
        lookup = next((c for c in element if c.tag == tag and c.get("grantedEffect") == effect_id), None)
        if lookup is None:
            lookup = append_child(element, etree.Element(tag))
            lookup.set("grantedEffect", effect_id)
        entry = next((c for c in lookup if c.get("skillIndex") == str(skill)), None)
        if entry is None:
            entry = append_child(lookup, etree.Element("MinionSkillIndexMap"))
            entry.set("skillIndex", str(skill))
        entry.set("statSetIndex", str(part))
    _touch(build)


def set_main_group(build: Build, group: int) -> Dict[str, Any]:
    """Point ``<Build mainSocketGroup>`` at group ``group`` (1-based)."""
    groups = _groups(build)
    index = _check_index(group, len(groups), "skill group")
    build_element = build.document.ensure_section("Build")
    before = _int_or_none(build_element.get("mainSocketGroup")) or 1
    set_attribute(build_element, "mainSocketGroup", str(index))
    _touch(build)
    return {"field": "mainSocketGroup", "old": before, "new": index}


def set_active_skill_set(build: Build, skill_set: str) -> Dict[str, Any]:
    section = _skills_section(build)
    known = {element.get("id") for element in _skill_sets(build)}
    if str(skill_set) not in known:
        raise NotFoundError(
            f"no skill set with id {skill_set!r}; known: {', '.join(sorted(k for k in known if k))}"
        )
    before = section.get("activeSkillSet")
    set_attribute(section, "activeSkillSet", str(skill_set))
    _touch(build)
    return {"field": "activeSkillSet", "old": before, "new": str(skill_set)}
