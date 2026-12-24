"""What a number from Path of Building leaves out, and why a damage number is 0.

Text only: nothing here calculates or corrects a number. :data:`EFFECTS` is a small table of
effects PoB is known not to count, each with where that was checked; :func:`not_modelled`
returns the ones a build uses. :func:`explain_damage` reads PoB's own answer
(:class:`~pob2_mcp.pob_calc.PoBCalc`, calculated with its groups) and says why damage is 0
and what TotalDPS, CombinedDPS and FullDPS each cover. :func:`notes` is both, in the shape a
tool adds to its answer.

The table was checked against PoB :data:`CHECKED_WITH`. Check it again after a PoB update: a
row PoB has caught up with must go, or a right number gets doubted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from .api import Build
from .live_gems import read_skill_groups
from .pob_calc import PoBCalc, PoBGroup

__all__ = ["CHECKED_WITH", "EFFECTS", "Effect", "change_notes", "explain_damage", "gem_notes", "not_modelled",
           "notes", "shown_lines"]

#: the PoB version the rows below were checked with
CHECKED_WITH = "0.27.0"

BANNERS = ("War Banner", "Defiance Banner", "Dread Banner")
_PLANTED = "bannerPlanted"


@dataclass(frozen=True)
class Effect:
    """One thing PoB does not count, and how to see that a build uses it."""

    name: str
    pob: str
    source: str
    gems: Tuple[str, ...] = ()
    node: Optional[int] = None
    #: part of a modifier line, lower case
    line: str = ""
    #: only matters for what the build gives its party
    party_only: bool = False


EFFECTS: Tuple[Effect, ...] = (
    Effect("Time of Need", "The life it restores and its removal of curses and ailments are not counted; "
           "adding it changes no recovery number.",
           "SkillStatMap.lua has no entry for skill_time_of_need_gain_x_life; measured", gems=("Time of Need",)),
    Effect("Convalescence", "Its energy shield recovery is not counted; adding it changes no number.",
           "act_int.lua ConvalescenceActivePlayer has no stat PoB maps; measured", gems=("Convalescence",)),
    Effect("Ghost Dance", "The energy shield its Ghost Shrouds recover is not counted.",
           "SkillStatMap.lua has no entry for the skill_base_ghost_dance stat; measured", gems=("Ghost Dance",)),
    Effect("Overwhelming Presence", "Neither the lower stun threshold nor the lower ailment threshold on enemies "
           "is counted, for you or in the party export.",
           "act_str.lua names the stats ..._+%_final, SkillStatMap.lua only ..._+%; measured",
           gems=("Overwhelming Presence",)),
    Effect("Intimidate", "The warcry does not make the enemy Intimidated, for you or in the party export. The "
           "Configuration option \"Is the enemy Intimidated?\" (conditionEnemyIntimidated) does, in the build "
           "that deals the damage.",
           "SkillStatMap.lua has no entry for warcry_intimidate_for_ms; measured", gems=("Intimidate",)),
    Effect("Frost Bomb", "The exposure of the first pulse is counted, its build-up with every further pulse is not.",
           "SkillStatMap.lua has no entry for active_skill_all_elemental_exposure_compounding_magnitude",
           gems=("Frost Bomb",)),
    Effect("Scarred Faith", "Two of its lines are not read: physical damage prevented recouped as energy shield, "
           "and no energy shield recovery from regeneration.",
           "PoB's modifier parser (modLib.parseMod) on each line", node=49547, line="scarred faith"),
    Effect("Corrupted Lifeforce", "Its more damage against enemies affected by Blood Boils is not read.",
           "PoB's modifier parser (modLib.parseMod) on the line", node=37046),
    Effect("Added attack damage from your main hand weapon", "The party export carries it only as a flag, without "
           "the damage, so another build's Party tab gets nothing from it.",
           "CalcOffence.lua GainMainHandDmgFromParent needs the giver's weapon; party export text",
           line="allies in your presence gain added attack damage equal", node=16249, party_only=True),
)


#: skills whose other part PoB gets at the wrong attack damage at one gem level: PoB's data
#: leaves the multiplier out of that level where it is 100%, so the first part's stays
#: (CalcActiveSkill.lua lays a stat set's level over the gem's). Skill: (part, gem level,
#: percent PoB uses). Checked over data.skills of CHECKED_WITH.
STAT_SET_GAPS: Dict[str, Tuple[str, int, int]] = {
    "Arctic Cyclone": ("Blood-Enhanced", 5, 26),
    "Blood Hunt": ("Explosion", 1, 50),
    "Cyclone": ("Blood-Enhanced", 5, 26),
    "Oil Barrage": ("Empowered", 1, 90),
    "Primal Strikes": ("Final Strike", 1, 80),
    "Rapid Assault": ("Final Strike", 1, 25),
    "Shield Charge": ("Collision", 5, 43),
    "Sword Slash": ("Sand Disk", 25, 398),
    "Viper's Bite": ("Serpent", 5, 142),
    "Whirling Slash": ("Whirlwind", 7, 115),
    "Whirlwind Lance": ("Whirlwind", 7, 180),
}


# --- reading a build -------------------------------------------------------------------

_TAGS = re.compile(r"\{(\w+):([^}]*)\}")
_LEADING_TAGS = re.compile(r"^(?:\{[^}]*\})+")


def _numbers(text: str) -> List[int]:
    return [int(n) for n in re.findall(r"\d+", text)]


def shown_lines(raw: str) -> List[str]:
    """An item's lines as PoB uses them: those of another version or variant than the
    selected one left out, without PoB's {tags}."""
    lines = [line.strip() for line in (raw or "").splitlines() if line.strip()]
    versions = sum(line.startswith("Version: ") for line in lines)
    version, variants, groups = versions or None, [], {}
    for line in lines:
        key, _, value = line.partition(": ")
        found = _numbers(value)
        if key == "Selected Version" and found:
            version = found[0]
        elif key == "Selected Variant Group" and len(found) == 2:
            groups[found[0]] = found[1]
        elif re.fullmatch(r"Selected (Alt )?Variant( \w+)?", key) and found:
            variants.append(found[0])
    shown = []
    for line in lines:
        prefix = _LEADING_TAGS.match(line)
        tags = {k: _numbers(v) for k, v in _TAGS.findall(prefix.group(0))} if prefix else {}
        if version and "version" in tags and version not in tags["version"]:
            continue
        if "variant" in tags:
            chosen = [groups.get(g) for g in tags["group"]] if "group" in tags else variants
            if chosen and not set(chosen) & set(tags["variant"]):
                continue
        shown.append(_LEADING_TAGS.sub("", line))
    return shown


def _slot_set(slot: str) -> Optional[int]:
    """The weapon set a slot belongs to; None for the slots every set shares."""
    match = re.fullmatch(r"Weapon [12]( Swap| Set (\d))?", slot)
    if not match:
        return None
    return int(match.group(2)) if match.group(2) else 2 if match.group(1) else 1


def _active_item_set(build: Build) -> Any:
    items = build.document.section("Items")
    if items is None:
        return None
    sets = items.findall("ItemSet")
    return next((s for s in sets if s.get("id") == items.get("activeItemSet")), sets[0] if sets else items)


def _main_weapon_set(build: Build, main_group: int) -> int:
    """The weapon set PoB calculates the main skill with (SkillsTab:GetSocketGroupWeaponSet)."""
    item_set = _active_item_set(build)
    active = 1
    if item_set is not None:
        text = item_set.get("weaponSet") or ""
        active = int(text) if text.isdigit() else 2 if item_set.get("useSecondWeaponSet") == "true" else 1
    skills = build.document.section("Skills")
    if skills is None:
        return active
    sets = skills.findall("SkillSet")
    chosen = next((s for s in sets if s.get("id") == skills.get("activeSkillSet")), sets[0] if sets else skills)
    groups = chosen.findall("Skill")
    if not 1 <= main_group <= len(groups):
        return active
    usable = [n for n in (1, 2, 3) if groups[main_group - 1].get(f"set{n}") != "false"]
    return active if active in usable or not usable else usable[0]


def _config_on(build: Build, name: str) -> bool:
    config = build.document.section("Config")
    if config is None:
        return False
    sets = config.findall("ConfigSet")
    chosen = next((s for s in sets if s.get("id") == config.get("activeConfigSet")), sets[0] if sets else config)
    return any(e.get("name") == name and e.get("boolean") == "true" for e in chosen.findall("Input"))


def _gem_groups(build: Build) -> Dict[str, List[int]]:
    """Gem name -> the switched-on socket groups that use it."""
    out: Dict[str, List[int]] = {}
    for group in read_skill_groups(build)["groups"]:
        if not group["enabled"]:
            continue
        for gem in group["gems"]:
            if gem["enabled"] and gem.get("name"):
                where = out.setdefault(gem["name"], [])
                if group["index"] not in where:
                    where.append(group["index"])
    return out


def _groups_text(groups: Sequence[int]) -> str:
    return f"group {groups[0]}" if len(groups) == 1 else "groups " + ", ".join(map(str, groups))


# --- what PoB leaves out ---------------------------------------------------------------

def _banner_rows(build: Build, gems: Dict[str, List[int]]) -> List[Dict[str, str]]:
    used = {name: gems[name] for name in BANNERS if name in gems}
    if not used:
        return []
    where = "; ".join(f"{name} in {_groups_text(groups)}" for name, groups in used.items())
    rows = []
    if _config_on(build, _PLANTED):
        rows.append({"effect": "Banner strength", "where": where,
                     "pob": "Too strong when the build has both \"Banner Skills have increased Aura Magnitudes\" and "
                            "\"Aura Skills have increased Magnitudes\": PoB multiplies the two, the game adds them.",
                     "source": "CalcOffence.lua AuraEffectMod (AuraEffect times Magnitude); resistances read in game, "
                               "December 2026"})
    else:
        held = " That includes banners in Enduring Legacy, which in game work without being planted, though " \
               "weaker than a planted one." if "Enduring Legacy" in gems else ""
        rows.append({"effect": "Banners", "where": where,
                     "pob": "Not counted now: PoB counts a banner's aura, also in the party export, only with the "
                            f"Configuration option \"Is Banner Planted?\" ({_PLANTED}) on.{held}",
                     "source": "act_str.lua effectCond BannerPlanted; measured"})
    if "Enduring Legacy" in gems:
        rows.append({"effect": "Enduring Legacy", "where": _groups_text(gems["Enduring Legacy"]),
                     "pob": "Its banners are weaker than planted ones: PoB's own data for the gem lists much less aura "
                            "magnitude (about half at high levels) and less area, but PoB applies neither. It shows "
                            "them at full strength, so what they give is less than PoB says. PoB also "
                            "charges too little Spirit for them.",
                     "source": "Data/Skills/other.lua SupportEnduringLegacyReservationPlayer; SkillStatMap.lua has no "
                               "entry for enduring_legacy_aura_effect_+%_final; Spirit seen in game"})
    twice = {name: groups for name, groups in used.items() if len(groups) > 1}
    if twice:
        rows.append({"effect": "The same banner twice",
                     "where": "; ".join(f"{name} in {_groups_text(groups)}" for name, groups in twice.items()),
                     "pob": "PoB counts one copy, at full strength. In game too only the stronger copy of a banner "
                            "counts: a planted one replaces the weaker one in Enduring Legacy, they do not add up. "
                            "While it is not planted, only the weaker one is left.",
                     "source": "CalcPerform.lua mergeBuff; measured; resistances read in game with and without the "
                               "Enduring Legacy banners, December 2026"})
    return rows


def gem_notes(names: Sequence[str], build: Optional[Build] = None) -> List[Dict[str, str]]:
    """Which of these gems do something PoB leaves out, for tools that measure gems: a gain
    of 0 for them says nothing. With `build`, banners too while its config has none planted."""
    wanted = {str(name).lower() for name in names}
    rows = [{"gem": gem, "pob": effect.pob} for effect in EFFECTS for gem in effect.gems if gem.lower() in wanted]
    try:
        planted = build is None or _config_on(build, _PLANTED)
    except Exception:  # noqa: BLE001 - a note must not cost the caller PoB's numbers
        planted = True
    if not planted:
        rows += [{"gem": name, "pob": f"Counted only with the Configuration option \"Is Banner Planted?\" ({_PLANTED}) "
                                      "on, and it is off."} for name in BANNERS if name.lower() in wanted]
    return rows


def change_notes(before: Union[Build, str], after: Union[Build, str]) -> List[Dict[str, Any]]:
    """The `not_modelled` rows a change brings in or takes out: there PoB's difference between
    the two builds leaves something out. Never raises, like :func:`notes`."""
    try:
        old, new = not_modelled(before), not_modelled(after)
    except Exception:  # noqa: BLE001 - a note must not cost the caller PoB's numbers
        return []
    return [row for row in new if row not in old] + [dict(row, removed=True) for row in old if row not in new]


def _item_rows(build: Build, weapon_set: int) -> Tuple[List[Dict[str, str]], List[Tuple[str, List[str]]]]:
    """Rows about the items themselves, and (where, lines) of every item PoB counts."""
    rows: List[Dict[str, str]] = []
    counted: List[Tuple[str, List[str]]] = []
    idle: List[str] = []
    for slot, item_id in build.items.slots().items():
        if item_id in ("", "0") or build.items.jewel_node(slot) is not None:
            continue
        item = build.items.get_item(slot)
        if item is None:
            continue
        where = f"{item.name} ({slot})"
        if _slot_set(slot) not in (None, weapon_set):
            idle.append(where)
            continue
        counted.append((where, shown_lines(item.raw_text)))
    # socketed jewels are listed per passive tree, not per item set
    for slot in build.items.jewel_sockets(taken_only=True):
        item = build.items.get_item(slot)
        if item is not None:
            where = f"{item.name} ({slot})"
            lines = shown_lines(item.raw_text)
            counted.append((where, lines))
            text = "\n".join(lines).lower()
            if "time-lost" in text and "in radius" in text \
                    and not re.search(r"^(radius: |upgrades radius to )", text, re.M):
                rows.append({"effect": "Time-Lost jewel without a radius", "where": where,
                             "pob": "Its \"in Radius\" lines do nothing: PoB needs a \"Radius: ...\" line in the "
                                    "item text. Paste the jewel again with that line.",
                             "source": "Item.lua jewelRadiusIndex; measured"})
    if idle:
        rows.append({"effect": f"Items outside weapon set {weapon_set}", "where": ", ".join(idle),
                     "pob": f"The main skill uses weapon set {weapon_set}, so its numbers leave these items out. "
                            "Skills set to the other weapon set do use them.",
                     "source": "CalcSetup.lua env.weaponSet; measured"})
    return rows, counted


def not_modelled(build: Union[Build, str], *, party: bool = False,
                 main_group: Optional[int] = None) -> List[Dict[str, str]]:
    """What the build uses and PoB does not (fully) count: ``effect``, ``where``, ``pob`` (what
    PoB does with it) and ``source`` (where that was checked). `party` adds what only matters
    for the build's party (the party export)."""
    if isinstance(build, str):
        build = Build.loads(build)
    gems = _gem_groups(build)
    if main_group is None:
        main_group = read_skill_groups(build)["main_socket_group"]
    item_rows, counted = _item_rows(build, _main_weapon_set(build, main_group))
    nodes = set(build.tree.nodes())
    rows = []
    for effect in EFFECTS:
        if effect.party_only and not party:
            continue
        where = [f"{name} in {_groups_text(gems[name])}" for name in effect.gems if name in gems]
        if effect.node in nodes:
            where.append(f"passive {effect.node}")
        if effect.line:
            where += [place for place, lines in counted if any(effect.line in line.lower() for line in lines)]
        if where:
            rows.append({"effect": effect.name, "where": "; ".join(where), "pob": effect.pob,
                         "source": effect.source})
    return rows + _banner_rows(build, gems) + item_rows


# --- why damage is 0, and what each DPS number covers ----------------------------------

def _value(output: Dict[str, float], key: str) -> float:
    return output.get(key) or 0.0


def _minion_dps(group: PoBGroup) -> float:
    return _value(group.minion_output or {}, "CombinedDPS")


def _named(group: PoBGroup) -> str:
    return f"{group.skill or group.label or 'no skill'} (group {group.index})"


def _why_zero(result: PoBCalc, main: PoBGroup) -> str:
    """One plain sentence for a main skill without damage, from what PoB reported."""
    name = _named(main)
    if main.error:
        return f"{name}: {main.error}."
    if main.disabled_reason:
        return f"PoB switched {name} off: \"{main.disabled_reason}\"."
    if not main.skill:
        return f"Group {main.index}, the main skill group, has no working skill gem."
    if _minion_dps(main):
        return (f"{name} deals its damage through its minion, {main.minion or 'which PoB lists apart'}: see "
                "MinionDPS (one minion) and the Minion.* stats.")
    if "Hit" not in main.skill_types:
        return f"{name} is the main skill, and PoB lists it as a skill that does not hit."
    if _value(main.output, "AverageDamage") or _value(main.output, "AverageHit"):
        return f"PoB has a damage per hit for {name} but no rate of use, so it gives no damage per second."
    return (f"PoB calculates no damage for {name} and gives no reason. That can mean PoB does not support the "
            "skill, so do not read the 0 as \"worth nothing\".")


def explain_damage(result: PoBCalc) -> List[str]:
    """Plain sentences on the damage numbers in `result` that are easy to misread; empty when
    none are, or when the result was calculated without its groups."""
    main = result.main
    if main is None:
        return []
    out: List[str] = []
    total, combined = _value(result.output, "TotalDPS"), _value(result.output, "CombinedDPS")
    full = _value(result.output, "FullDPS")
    if not total and not combined:
        out.append(_why_zero(result, main))
        others = [g for g in result.groups if g is not main and g.enabled
                  and (_value(g.output, "CombinedDPS") or _minion_dps(g))]
        if others and not _minion_dps(main):
            out.append("Groups PoB does show damage for: " + ", ".join(_named(g) for g in others)
                       + ". TotalDPS and CombinedDPS only cover the main skill group; edit_build "
                       "{\"type\": \"main_group\"} changes it.")
    elif not total:
        out.append(f"TotalDPS is 0 because it only counts hits; the damage of {_named(main)} is damage over time "
                   "(CombinedDPS, TotalDotDPS).")
    elif combined < total * 0.999:
        out.append(f"For {_named(main)} PoB shows damage per use, so CombinedDPS is one use, not a second. "
                   "TotalDPS is per second.")
    if not main.enabled:
        out.append(f"{_named(main)} is switched off in PoB, which still shows its numbers as the main skill.")
    elif main.skill and any(g.get("inactive_reason") == "disabled" and not g.get("support") for g in main.gems):
        off = [g["name"] for g in main.gems if g.get("inactive_reason") == "disabled" and not g.get("support")]
        out.append(f"{', '.join(off)} is switched off in group {main.index}; the numbers are for {main.skill}.")
    counted = [g for g in result.groups if g.in_full_dps and g.enabled]
    if not counted:
        if not full:
            out.append("FullDPS is 0 because no skill group has \"Include in Full DPS\" ticked in PoB. It says "
                       "nothing about the damage of the build.")
    elif [g.index for g in counted] != [main.index]:
        out.append("FullDPS adds up the groups ticked \"Include in Full DPS\": "
                   + ", ".join(_named(g) for g in counted) + f". TotalDPS and CombinedDPS are {_named(main)} alone.")
    return out


def _stat_set_rows(result: PoBCalc) -> List[Dict[str, str]]:
    """The groups with a skill at the one gem level where PoB's data is wrong for one of its parts."""
    rows = []
    for group in result.groups:
        for gem in group.gems:
            gap = STAT_SET_GAPS.get(gem.get("name"))
            if not gap or not group.enabled or (gem.get("effective_level") or gem.get("level")) != gap[1]:
                continue
            part, level, used = gap
            rows.append({"effect": f"{gem['name']}: {part}", "where": f"{gem['name']} in group {group.index}",
                         "pob": f"At gem level {level}, PoB calculates the {part} part with {used}% attack damage, "
                                "the first part's, where it is 100%. Its numbers for that part are wrong; the "
                                "other parts and levels are not affected.",
                         "source": "the skill's data: this level has no multiplier for that part, the levels "
                                   "around it go through 100%"})
    return rows


def notes(build: Union[Build, str], result: Optional[PoBCalc] = None, *, party: bool = False) -> Dict[str, Any]:
    """What a tool adds to its answer: ``not_modelled`` and ``damage_notes``, each only when
    there is something to say. Never raises: a note that cannot be made must not cost the
    caller PoB's numbers, so the reason comes back as ``notes_error``."""
    out: Dict[str, Any] = {}
    try:
        rows = not_modelled(build, party=party, main_group=result.main_group if result else None)
        rows += _stat_set_rows(result) if result else []
        if rows:
            out["not_modelled"] = rows
        damage = explain_damage(result) if result else []
        if damage:
            out["damage_notes"] = damage
    except Exception as exc:  # noqa: BLE001 - see the docstring
        out["notes_error"] = f"{type(exc).__name__}: {exc}"
    return out
