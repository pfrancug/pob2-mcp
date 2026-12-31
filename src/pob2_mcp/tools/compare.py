"""Compare tools: changes side by side, many trials, and what differs between two builds."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .. import background, diagnostics
from ..api import Build
from ..build_diff import describe_diff
from ..objective import Objective
from . import changes as changes_tools, common, evaluate as evaluate_tools
from .common import mcp


@mcp.tool()
def compare_changes(changes: List[Dict[str, Any]], fields: Optional[List[str]] = None,
    expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """What-if: PoB's numbers for a build before and after `changes` (same shapes as edit_build).

    The build is not changed; PoB calculates a hidden copy. `not_modelled` lists what the
    change brings in or takes out (`removed`) that PoB does not count, so the difference leaves it out.
    `new_problems` is what the change breaks (a support that does nothing, a skill the weapon
    cannot use, unmet requirements, negative Spirit, a resistance below its cap): tell the user.

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        with common.Bridge() as bridge:
            xml = bridge.read()
            build = Build.loads(xml)
            applied = changes_tools._apply_changes(build, changes, bridge)
        before, was = common._checked(xml, fields)
        after, now = common._checked(build.to_xml(), fields)
        out = {"source": "Path of Building", "applied": applied, "stats": common._delta(before, after, fields),
               "new_problems": common._new_problems(was, now, tried=True)}
        uncounted = diagnostics.change_notes(xml, build)
        if uncounted:
            out["not_modelled"] = uncounted
        return out
    return common._safe(run, expected_build=expected_build, build=build)


@mcp.tool()
def compare_options(options: Dict[str, List[Dict[str, Any]]], fields: Optional[List[str]] = None,
                    sort_by: str = "",
    expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """Try several alternatives at once: {"option name": [changes...], ...} (shapes as edit_build).

    PoB calculates each on a hidden copy of the build; nothing is changed. Returns
    the current numbers and each option's numbers and difference, best first when
    sort_by names a stat (e.g. "CombinedDPS", "Life"). `new_problems` is what an option breaks,
    as in compare_changes; it does not move the option down the list.

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        with common.Bridge() as bridge:
            xml = bridge.read()
            variants = {}
            for name, changes in options.items():
                build = Build.loads(xml)
                variants[name] = (changes_tools._apply_changes(build, changes, bridge), build.to_xml())
        current, was = common._checked(xml, fields)
        results = []
        for name, (applied, variant_xml) in variants.items():
            stats, now = common._checked(variant_xml, fields)
            results.append({"option": name, "applied": applied, "stats": common._delta(current, stats, fields, keep=sort_by),
                            "new_problems": common._new_problems(was, now, tried=True)})
            uncounted = diagnostics.change_notes(xml, variant_xml)
            if uncounted:
                results[-1]["not_modelled"] = uncounted
        if sort_by:
            def key(row: Dict[str, Any]) -> float:
                value = row["stats"].get(sort_by, {}).get("after")
                return value if isinstance(value, (int, float)) else float("-inf")
            results.sort(key=key, reverse=True)
        return {"source": "Path of Building", "current": current, "options": results}
    return common._safe(run, expected_build=expected_build, build=build)


@mcp.tool()
def evaluate_many(trials: List[Dict[str, Any]], fields: Optional[List[str]] = None,
                  config: Optional[Dict[str, Any]] = None, sort_by: str = "",
                  limit: int = 0, verify: int = 0, goals: Optional[Dict[str, float]] = None,
                  limits: Optional[List[Dict[str, Any]]] = None,
    expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """Try many independent changes to a build at once with PoB's fast calculator
    (the one behind its node power and gem sorting): about 5 ms per passive, 9 ms per gem
    swap. The build is not changed; nothing is saved.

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
      gems         [{"group": 1, "slot": 2, "gem": "Spark", "level": 18, "quality": 20}]: put the
                   gem in that socket group slot (1-based; one past the end adds; "gem": null
                   removes). Without "gem", only the level or quality of the gem there
                   changes; without quality, the slot's quality stays (0 for an added gem)
      new_groups   [["Spark", "Added Cold Damage"]]: add socket groups; later trials in the
                   same list address them as the next group number
      item         {"slot": "Helmet", "text": "<item text>"}: replace the item in that slot.
                   Modifier labels and rolls the text lost are put back when PoB knows them;
                   `item_text` on the result says which, and warns about the rest
      remove_item  "Helmet": empty that item slot (equipment or jewel socket)
      anoint       "Notable name" or node id, or {"node": ..., "slot": "Amulet"}: anoint the
                   item in that slot (default Amulet) with the notable, replacing its anoint
      mods         ["+100 to maximum Life"]: add these modifier lines, as PoB's
                   Configuration tab "Custom Modifiers" does (a line PoB does not
                   understand is refused)
      config       {"var": value}: Configuration options for this trial only, e.g.
                   {"conditionMoving": true}. The change is still against the build as it is,
                   so add a trial with only the config to see what the option does by itself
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
    `verified` (the full numbers' `change`, `matches`, and `differences` when they differ), and
    `verification` sums it up.

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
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
        answer = evaluate_tools._evaluate(trials, fields, config, verify=verify, score=score, objective=objective,
                                          typed_items=True, full_dps="FullDPS" in (fields or ()))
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
        gems = [entry["gem"] for t in trials for entry in t.get("gems") or [] if entry.get("gem")]
        gems += [name for t in trials for names in t.get("new_groups") or [] for name in names]
        uncounted = diagnostics.gem_notes([str(g) for g in gems])
        if uncounted:
            answer["not_counted_by_pob"] = uncounted
        return {**answer, "results": rows}
    return common._safe(run, expected_build=expected_build, build=build)


def _passive_names() -> Dict[int, Dict[str, Any]]:
    """Node id -> name and type from PoB's tree; empty when PoB cannot say."""
    try:
        reply = common._request("look_passives", limit=5000, rank=True)
        # the tree's own name: a passive the open build has made a choice for is renamed
        names = {int(n["id"]): {**n, "name": n.get("tree_name") or n.get("name")} for n in reply.get("passives", [])}
    except Exception:  # noqa: BLE001 - names are a nicety, the ids still stand
        return {}
    try:
        for reward in common._request("look_quests").get("quest_rewards", []):
            if reward.get("options") and int(reward["id"]) in names:
                names[int(reward["id"])]["options"] = {o["effect_id"]: o["name"] for o in reward["options"]}
    except Exception:  # noqa: BLE001 - the effect ids still stand
        pass
    return names


def _differences(xml_a: str, xml_b: str) -> Dict[str, Any]:
    return describe_diff(Build.loads(xml_a), Build.loads(xml_b), _passive_names())


def _needs_open(expected_build: str, a: str, b: str) -> None:
    if expected_build and not {a, b} & {"", "open"}:
        raise ValueError('expected_build is for the open build, but neither side is "open"')


def _build_xml(ref: str) -> str:
    return common._open_xml() if ref in ("", "open") else common._library_file(ref)


def _compare_two(run: Any, a: str, b: str, expected_build: str) -> Dict[str, Any]:
    """Run a tool about two builds. With an open side the hidden PoB holds a copy of the open
    build, else it holds `a`, and the open build is not read."""
    def checked() -> Dict[str, Any]:
        _needs_open(expected_build, a, b)
        return run()

    if {a, b} & {"", "open"}:
        build: Optional[str] = ""
    elif expected_build or background.switched_off():  # refused above; or PoB on screen, as before
        build = None
    else:
        build = a
    return common._safe(checked, expected_build=expected_build, build=build)


@mcp.tool()
def diff_builds(a: str, b: str = "open",
    expected_build: str = "") -> Dict[str, Any]:
    """What differs between two builds in what each has active, in plain terms: gear and tree
    jewels, passives, gems, configuration, custom modifiers, party buffs.

    a, b: a path in PoB's build folder, or "open" for the build open in PoB; neither has to be
    the open one. Nothing is changed. Shows items per slot (lines only on one side: modifiers,
    quality, runes; a tree jewel's slot is "Jewel <passive id>"), passives only in a or only in b (with names) and
    those taken with another choice or in another weapon set, gem differences per socket group
    (level, quality, on or off, part, minion, stages, count), and Configuration: what the player
    chose in `config`, what PoB fills in itself in `config_filled_in_by_pob`. `identical` is
    true only when the saved builds do not differ either; a difference outside what is active
    (another set, an item not worn) shows as `other_differences`. For the numbers, use
    compare_builds.

    expected_build: name or path of the build that must be open; refuses if another one is.
    """
    def run() -> Dict[str, Any]:
        return {"source": "Path of Building", "a": a, "b": b,
                **_differences(_build_xml(a), _build_xml(b))}
    return _compare_two(run, a, b, expected_build)


@mcp.tool()
def compare_power(other: str, stat: str = "CombinedDPS", categories: Optional[List[str]] = None,
                  limit: int = 30, offset: int = 0,
    expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """PoB's Compare tab "Power Report": what each thing another build has, and this one
    lacks, would be worth on this one (the open build unless `build` names another), one change
    at a time.

    `other` is a path in PoB's build folder. `stat` is one PoB ranks by there (CombinedDPS,
    FullDPS, TotalDPS, AverageDamage, Life, EnergyShield, TotalEHP, Spirit, Armour, Evasion,
    ...). `categories`: any of "tree", "items" (jewels too), "skill_gems" (whole groups),
    "support_gems" (of the other build's main skill, added to yours), "config" (default all).

    `changes` are best first: `category`, `name`, `impact` (change of the stat) and
    `impact_percent`; passives also `points` to reach them and `impact_per_point`. Losses
    are negative. Like PoB, it leaves out changes worth nothing, ascendancy passives and
    items with the same name as yours. Each change is measured alone, so they do not add up.
    Neither build is changed.

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        xml = common._library_file(other)
        answer = common._request("power_report", timeout=180.0, xml=xml, stat=stat,
                                 categories=list(categories or []), limit=limit, offset=offset,
                                 **common._expect(expected_build))
        return {"source": "Path of Building", "other": other, **answer}
    return common._safe(run, expected_build=expected_build, build=build)


@mcp.tool()
def compare_builds(a: str, b: str = "open", fields: Optional[List[str]] = None,
                   differences: bool = True,
    expected_build: str = "") -> Dict[str, Any]:
    """PoB's numbers for two builds side by side, and what differs between them.

    Each is a path in PoB's build folder, or "open"; neither has to be the open one.
    differences=false leaves out the gear, passive, gem and configuration differences (see
    diff_builds).

    expected_build: name or path of the build that must be open; refuses if another one is.
    """
    def run() -> Dict[str, Any]:
        xml_a, xml_b = _build_xml(a), _build_xml(b)
        first, second = common._calc(xml_a, fields), common._calc(xml_b, fields)
        out = {"source": "Path of Building", "a": a, "b": b, "stats": common._delta(first["stats"], second["stats"], fields)}
        if differences:
            out["differences"] = _differences(xml_a, xml_b)
        notes = {side: found for side, xml in (("a", xml_a), ("b", xml_b)) if (found := diagnostics.notes(xml))}
        if notes:
            out["notes"] = notes
        return out
    return _compare_two(run, a, b, expected_build)
