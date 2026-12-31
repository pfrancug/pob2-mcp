"""Check tools: warnings, where a number comes from, scenarios, Configuration audit and the
one-call analysis."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import legality, live_edit, party
from ..api import Build
from ..exceptions import PoB2Error
from ..pob_calc import PoBCalcError, PoBUnavailable, calculate
from . import build as build_tools, changes as changes_tools, common, evaluate as evaluate_tools
from . import rankings as rankings_tools, solve as solve_tools
from .common import mcp


def _with_config(xml: str, settings: Dict[str, Any]) -> str:
    """The build's XML with these (checked) Configuration options set."""
    build = Build.loads(xml)
    for var, value in settings.items():
        live_edit.set_config(build, var, value)
    return build.to_xml()


def _numbers_with_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """The parts of PoB's `look_warnings` answer that depend on the Configuration, calculated by
    PoB on a hidden copy with these options."""
    settings = evaluate_tools._config_settings(config)
    result = calculate(_with_config(common._open_xml(), settings), groups=False, flags=True)
    out, flags = result.output, result.flags or {}
    answer: Dict[str, Any] = {"measured_with": settings, "resists": [], "reservation": [],
                              "granted_groups_counted": flags.get("granted_groups_counted")}
    if "warnings" in flags:
        answer["warnings"] = flags["warnings"]
    for kind in ("Fire", "Cold", "Lightning", "Chaos"):
        if f"{kind}Resist" in out:
            answer["resists"].append({"type": kind, "value": out[f"{kind}Resist"],
                                      "missing": out.get(f"Missing{kind}Resist"),
                                      "over_cap": out.get(f"{kind}ResistOverCap")})
    for pool in ("Life", "Mana", "Spirit"):
        if pool in out and f"{pool}Unreserved" in out:
            answer["reservation"].append({"pool": pool, "total": out[pool], "unreserved": out[f"{pool}Unreserved"],
                                          "reserved": out.get(f"{pool}Reserved")})
    return common._clean(answer)


@mcp.tool()
def build_warnings(config: Optional[Dict[str, Any]] = None, build: str = "") -> Dict[str, Any]:
    """What PoB itself flags about the open build: the lines of its red "Warnings" badge
    (a Strength, Dexterity or Intelligence requirement you do not meet, too many passive
    or ascendancy points, an unreserved Life, Mana or Spirit pool below zero, damage over
    the game's limit, jewel or socket limits, ...), plus PoB's own numbers for each
    resistance (value, how much is missing to the cap, how much is over it) and for each
    reservation pool (total, unreserved, reserved).

    `quest_rewards` lists PoB's quest reward passives (free passives standing alone on the
    tree; PoB 0.27 moved quest rewards there from the Configuration tab) with whether each
    is taken and, for pick-one rewards, the options and the one chosen.

    `attention` lists the resistances below their cap, the pools with nothing unreserved,
    two supports of the same family on one skill (PoB silently counts only one), supports that
    do nothing, item lines and custom modifiers PoB cannot read (`unread_item_lines`,
    `custom_modifiers`; PoB leaves them out of every number), and quest reward passives not
    taken, so the problems are easy to spot. The open build is not changed.

    config: Configuration options to check with, for this answer only, e.g. {"bannerPlanted": true};
    PoB then calculates the warnings, resistances and pools on a hidden copy.

    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        answer = common._request("look_warnings")
        if config:
            answer.update(_numbers_with_config(config))
        attention = []
        for res in answer.get("resists", []):
            if (res.get("missing") or 0) > 0:
                attention.append(f"{res['type']} resistance is {res['value']}%, {res['missing']}% below its cap")
        for pool in answer.get("reservation", []):
            if pool["unreserved"] < 0:
                attention.append(f"{pool['pool']} is over-reserved (unreserved {pool['unreserved']})")
            elif pool["total"] and pool["unreserved"] == 0:
                attention.append(f"{pool['pool']} is fully reserved")
        attention += [legality.family_line(f) for f in answer.pop("same_family", None) or []]
        for idle in answer.pop("idle_gems", None) or []:
            if idle["reason"] in ("cannot_apply", "unsupported"):  # the superseded ones are listed above
                attention.append(f"{idle['gem']} in group {idle['group']} does nothing: "
                                 + common.IDLE_REASONS[idle["reason"]])
        for item in answer.get("unread_item_lines") or []:
            attention.append(f"PoB cannot read {len(item['lines'])} line(s) of {item['item']} ({item['slot']}), so its "
                             "numbers leave them out: " + "; ".join(item["lines"]))
        for block in answer.get("custom_modifiers") or []:
            if block.get("enabled") and block.get("not_read"):
                attention.append("PoB cannot read these custom modifiers, so they do nothing: "
                                 + "; ".join(block["not_read"]))
        granted = answer.pop("granted_groups_counted", None) or []
        if granted and any("too many gem groups" in line for line in answer.get("warnings", [])):
            attention.append(legality.granted_group_line(granted, legality.gem_group_excess(answer["warnings"])))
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
    return common._safe(run, build=build)


@mcp.tool()
def explain_stat(stat: str = "", skill: str = "", group: int = 0, minion: bool = False, limit: int = 6,
                 max_rows: int = 40, buff_mode: str = "", build: str = "") -> Dict[str, Any]:
    """How PoB arrived at a number: the rows of PoB's Calcs tab that show the stat, each
    with the value PoB displays there and the breakdown PoB pops up when you hover the
    row: its formula lines (e.g. "5 (base) x 1.18 (increased/reduced) = 5.90%"), its
    per-source tables, and the modifiers with their value, notes and where each comes
    from (item name, passive, gem, base, ...). Use it to answer "why is X this number"
    and "where does X come from".

    `skill` picks the skill to explain, by name or part of one ("Ice Shot"); `group` picks
    it by the skill group number get_stats lists, or tells apart two groups with the same
    skill. Without either it is the sidebar's main skill, the one get_stats answers for,
    whatever the Calcs tab has selected. Another skill is calculated by PoB on a hidden
    copy. The answer names the `skill` and `group` it explains.

    `stat` is a PoB stat name as get_stats returns it (Life, FireResist, CritChance,
    TotalDPS, AverageDamage, ...). Each row's `match` says why it is there, best first:
    "shows" (the row shows that stat, or one hand's share of it), "breakdown" (its
    breakdown is that stat's), "modifiers" (it reads modifiers of that name),
    "enemy modifiers" (modifiers on the enemy, e.g. the enemy's own crit chance) or
    "label". `exact` is false when no row shows the stat itself. Plain words ("cooldown",
    "stun") match the Calcs tab's row labels instead. Without a match (or with no `stat`)
    `available` lists the rows PoB has for the skill, with the stat names each one uses.
    A row with `for_skill` comes from the Calcs tab's own calculation (buffs and curses), which is
    for that skill, the one picked there. `minion` explains the minion's numbers. `limit` caps the rows, `max_rows` the lines of
    each table (`total_rows` gives the full count).

    `buff_mode` is the Calcs tab's "Mode": "unbuffed", "buffed", "combat" (in combat) or
    "effective" (effective DPS, what get_stats and the sidebar use) explains the numbers of
    that mode; "all" explains as usual and adds `by_buff_mode`, the stat in each of the
    four modes. Both are calculated on a hidden copy.

    The build is not changed.

    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        extra = {"buff_mode": buff_mode} if buff_mode else {}
        answer = common._request("look_breakdown", timeout=60.0, stat=stat, skill=skill, group=group,
                                 minion=minion, limit=limit, max_rows=max_rows, **extra)
        if buff_mode and "buff_mode" not in answer and "by_buff_mode" not in answer:
            raise RuntimeError("PoB runs an older bridge that ignores buff_mode; call pob_restart")
        answer["source"] = "Path of Building"
        notes = []
        if answer.get("same_skill_in_groups"):
            others = ", ".join(str(number) for number in answer["same_skill_in_groups"])
            notes.append(f"{answer['skill']} is also in group {others}; this is group {answer['group']}, "
                         "pass `group` for another one")
        if not answer.get("rows"):
            notes.append((f"PoB's Calcs tab shows no row for {stat!r}; " if stat else "")
                         + "pick a row from `available` and pass one of its stat names")
        elif stat and not answer.get("exact"):
            notes.append(f"no row shows a stat named {stat!r}; these rows only use modifiers of that name "
                         "or match by label")
        if notes:
            answer["note"] = ". ".join(notes)
        return common._clean(answer)
    return common._safe(run, build=build)


#: PoB's own enemy presets of the Configuration tab (the "Is the enemy a Boss?" list)
SCENARIOS = {
    "mapping": {"enemyIsBoss": "None"},
    "boss": {"enemyIsBoss": "Boss"},
    "pinnacle": {"enemyIsBoss": "Pinnacle"},
    "uber": {"enemyIsBoss": "Uber"},
}


_RESISTS = ("FireResist", "ColdResist", "LightningResist", "ChaosResist")


@mcp.tool()
def evaluate_scenarios(scenarios: Optional[Dict[str, Dict[str, Any]]] = None,
                       fields: Optional[List[str]] = None,
                       expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """PoB's numbers for the open build against different enemies, side by side. Each
    scenario is the Configuration options to measure with (checked like set_config);
    the build and its own configuration are not changed.

    Without `scenarios` it runs PoB's enemy presets: mapping (not a boss), boss,
    pinnacle and uber. A scenario may be any {"var": value} set, e.g.
    {"pinnacle, 84": {"enemyIsBoss": "Pinnacle", "enemyLevel": 84}}. `fields` are PoB stat
    names (default: the get_stats headline list). Returns the stats per scenario, and for
    each one how it differs from the first. A scenario has `banners_in_game` when PoB gets the
    build's banners wrong: the stats that differ, as PoB shows them (`pob`) and with the banners as
    strong as in game (`in_game`); `banners` says why. Tell the user both.

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        chosen = scenarios or SCENARIOS
        keys = list(fields) if fields else list(common.HEADLINE)
        with common.Bridge(timeout=120.0) as bridge:
            xml = bridge.read()
            rows: Dict[str, Any] = {}
            notes: Dict[str, Any] = {}
            for name, config in chosen.items():
                known = common._request("look_config", vars=list(config), limit=200)
                options = {option["var"]: option for option in known.get("options", [])}
                unknown = [var for var in config if var not in options]
                if unknown:
                    raise ValueError(f"scenario {name!r}: PoB has no config option {', '.join(unknown)}; "
                                     "use list_config to find the var")
                settings = {var: build_tools._config_value(options[var], value) for var, value in config.items()}
                with common.WhatIf(xml, fields=keys, bridge=bridge, config=settings) as wi:
                    rows[name] = {"config": settings, "stats": common._clean(dict(wi.base))}
                found = common._banners_in_game(_with_config(xml, settings), rows[name]["stats"], keys)
                if found:
                    found = found["banners_in_game"]
                    notes = notes or {k: found[k] for k in ("why", "strength", "error") if k in found}
                    rows[name]["banners_in_game"] = found.get("stats", {})
        first = next(iter(rows.values()))["stats"]
        for index, row in enumerate(rows.values()):
            if index:
                row["vs_first"] = {k: {"after": v, "change": v - first[k]} for k, v in row["stats"].items()
                                   if k in first and v != first[k]}
        return {"source": "Path of Building", "scenarios": rows, **({"banners": notes} if notes else {})}
    return common._safe(run, expected_build=expected_build, build=build)


@mcp.tool()
def audit_config(limit: int = 80, build: str = "") -> Dict[str, Any]:
    """What the open build's Configuration tab assumes: every option that differs from PoB's
    default (enemy type and level, charges, conditions, ...) with its
    value and default, grouped by section, so a number is not read without knowing what it
    was measured against. `enemy` lists every enemy option with a value PoB applies (level,
    resistances, armour, damage, ...): `filled_in_by_pob` marks the ones PoB fills in itself from
    the enemy type and level, `is_default` those nobody changed. `custom_modifiers` has the
    typed-in modifiers, with the lines PoB cannot read in `not_read`. The build is not changed.

    `sources` checks the buffs, charges and enemy debuffs that are switched on: `no_source` names
    those no item, passive, gem or custom modifier of the build mentions as something it causes, each
    with `without` (what PoB's numbers become with the option off) and `only_used_by` (lines that need
    it). `without_all`: all of them off. A party member, or a text PoB does not have, can still be the
    source, so ask the player rather than calling it wrong. `found` has the lines that do name it,
    `depends_on_play` what no text can prove (killed recently, enemy moving).

    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        changed = common._request("look_config", relevant_only=False, changed_only=True, limit=limit)
        enemy = common._request("look_config", relevant_only=False, query="enemy", limit=200)
        sections: Dict[str, List[Dict[str, Any]]] = {}
        for option in changed.get("options", []):
            sections.setdefault(option.get("section") or "Other", []).append(
                {k: option[k] for k in ("var", "label", "value", "default") if k in option})
        rows = []
        for o in enemy.get("options", []):
            applied = o.get("applied")
            if applied is None:  # an older bridge, or an option without a value
                applied = o["value"] if o.get("value") is not None else o.get("default")
            if not (o.get("section") or "").startswith("Enemy") or applied is None:
                continue
            row = {"var": o["var"], "label": o["label"], "value": applied,
                   "is_default": o.get("value") is None or o.get("value") == o.get("default")}
            if o.get("filled_in_by_pob"):
                row["filled_in_by_pob"] = True
            rows.append(row)
        answer = {"source": "Path of Building", "changed_total": changed.get("total", 0),
                  "changed_by_section": sections, "enemy": rows}
        if changed.get("total", 0) > len(changed.get("options", [])):
            answer["not_shown"] = changed["total"] - len(changed["options"])
        if changed.get("custom_modifiers"):
            answer["custom_modifiers"] = changed["custom_modifiers"]
        try:
            answer["sources"] = _config_sources()
        except (PoB2Error, PoBCalcError, PoBUnavailable, ValueError) as exc:
            answer["sources"] = {"could_not_check": str(exc)}
        return answer
    return common._safe(run, build=build)


def _ailment_chances(ailments: List[str]) -> Dict[str, str]:
    """Which of the build's skills PoB gives a chance to cause each ailment with their hits."""
    fields = {f"{hand}{a}ChanceOn{kind}": a for a in ailments for hand in ("", "MainHand.", "OffHand.")
              for kind in ("Hit", "Crit")}
    out: Dict[str, str] = {}
    with common.WhatIf(common._open_xml(), fields=list(fields)) as wi:
        for group in wi.group_outputs():
            for stat, value in (group.get("out") or {}).items():
                if stat in fields and isinstance(value, (int, float)) and value > 0:
                    out.setdefault(fields[stat], f"group {group['group']}: {group['skill']}")
    return out


def _config_sources() -> Dict[str, Any]:
    """The switched-on buffs and debuffs, by whether something in the build can cause them."""
    known = common._request("look_sources")
    rows = known.get("checked") or []
    wanted = sorted({r["ailment"] for r in rows if r.get("ailment") and not r.get("sources")})
    hits = _ailment_chances(wanted) if wanted else {}
    missing, found = [], []
    for row in rows:
        entry = {k: row[k] for k in ("var", "label", "value")}
        if row.get("sources"):
            found.append({**entry, "named_by": row["sources"]})
        elif row.get("ailment") in hits:
            found.append({**entry, "named_by": [{"from": hits[row["ailment"]],
                                                 "line": f"PoB gives its hits a chance to cause {row['ailment']}"}]})
        else:
            if row.get("used_by"):
                entry["only_used_by"] = row["used_by"]
            missing.append(entry)
    out: Dict[str, Any] = {"no_source": missing, "found": found,
                           "depends_on_play": [{k: r[k] for k in ("var", "label", "value")}
                                               for r in known.get("not_checked") or []]}
    if missing:
        off = {m["var"]: False if m["value"] is True else 0 for m in missing}
        trials = [{"name": var, "config": {var: value}} for var, value in off.items()]
        if len(trials) > 1:
            trials.append({"name": "", "config": off})
        answer = evaluate_tools._evaluate(trials, None, None, max_trials=evaluate_tools.MAX_RANK_TRIALS)
        for entry, row in zip(missing + [out], answer["rows"]):
            key = "without_all" if entry is out else "without"
            entry[key] = ({k: {"before": answer["base"][k], **v} for k, v in row["change"].items()}
                          if row.get("ok") else {"error": row.get("error")})
    return out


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
        for key, name in (("drop_groups", "switch_off"), ("drop", "switch_off")):
            if gap.get(key):
                row[name] = [{"group": d["group"], "gems": d["gems"]} for d in gap[key][:3]]
        if gap.get("drop_any"):
            row["switch_off_any"] = {"pick": gap["drop_any"]["pick"],
                                     "of": [{"group": d["group"], "gems": d["gems"]} for d in gap["drop_any"]["of"]]}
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


#: the damage types PoB gives a largest survivable hit for
_HIT_TYPES = ("Physical", "Fire", "Cold", "Lightning", "Chaos")


def _advice_hits(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """PoB's largest survivable hit per damage type, and the type with the smallest one."""
    xml = common._open_xml()
    if config:
        xml = _with_config(xml, evaluate_tools._config_settings(config))
    output = calculate(xml, groups=False).output
    hits = {kind: output[f"{kind}MaximumHitTaken"] for kind in _HIT_TYPES if f"{kind}MaximumHitTaken" in output}
    if not hits:
        return {"error": "PoB gives no largest survivable hit for this build"}
    smallest = min(hits.values())
    return {"weakest": [kind for kind, hit in hits.items() if hit == smallest], "largest_hit_survived": hits}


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


#: how many things beyond `top` the advisor looks at, to replace those that help the party
_PARTY_EXTRA = 6


def _advice_rank(rank: Callable[..., Dict[str, Any]], metric: str, **params: Any) -> Tuple[Dict[str, Any], Dict[str, float]]:
    """A ranking by the advisor's goals, and the goals used: a build without damage of its own
    (a support) is ranked by TotalEHP alone."""
    goals = _advice_goals(metric)
    ranked = rank(goals=goals, **params)
    if metric in goals and len(goals) > 1 and f"{metric} is 0 for this build" in str(ranked.get("error")):
        goals = _advice_goals("TotalEHP")
        ranked = rank(goals=goals, **params)
    return ranked, goals


def _split_party(rows: List[Dict[str, Any]], top: int, config: Optional[Dict[str, Any]],
                 change: Callable[[Dict[str, Any]], Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The first `top` rows (weakest first) whose removal changes nothing PoB's party export
    holds, and the rows before them whose removal does, each with those effects in `gives`."""
    own: List[Dict[str, Any]] = []
    helps: List[Dict[str, Any]] = []
    if not rows:
        return own, helps
    settings = evaluate_tools._config_settings(config)
    with common.Bridge(timeout=120.0) as bridge:
        xml = _with_config(bridge.read(), settings)

        def export(text: str) -> List[Dict[str, str]]:
            return bridge.request("party_export", timeout=60, xml=text).get("sections") or []

        before = export(xml)
        for row in rows:
            if len(own) == top:
                break
            build = Build.loads(xml)
            changes_tools._apply_changes(build, [change(row)])
            gives = party.describe_change(before, export(build.to_xml()))
            if gives:
                helps.append(dict(row, gives=[f"{g['kind']}: {g['name']} ({g['what']} without it)" for g in gives]))
            else:
                own.append(row)
    return own, helps


def _advice_items(top: int, metric: str, config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    ranked, goals = _advice_rank(rankings_tools.rank_items, metric, config=config, verify=0)
    if "error" in ranked:
        return ranked
    candidates = [r["slot"] for r in ranked.get("results", [])[::-1][:top + _PARTY_EXTRA]]
    if not candidates:
        return {"weakest": [], "helps_party": [], "goals": goals}
    weakest = candidates
    checked = rankings_tools.rank_items(slots=weakest, config=config, verify=len(weakest), goals=goals)
    if "error" in checked:
        return checked
    rows = []
    for r in sorted(checked["results"], key=lambda r: r["worth"]):
        verified = r.get("verified") or {}
        rows.append({"slot": r["slot"], "item": r.get("item"), "worth": verified.get("worth", r["worth"]),
                     "why": _advice_why(r, "it"),
                     "checked_with_full_calculation": bool(verified.get("ok") and verified.get("matches"))})
    own, helps = _split_party(rows, top, config, lambda r: {"type": "remove_item", "slot": r["slot"]})
    return {"weakest": own, "helps_party": helps, "goals": goals}


def _advice_passives(top: int, metric: str, config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    look_at = min(top + _PARTY_EXTRA, evaluate_tools.MAX_VERIFY)
    ranked, goals = _advice_rank(rankings_tools.rank_allocated, metric, config=config, limit=look_at, verify=look_at)
    if "error" in ranked:
        return ranked
    rows, behind = [], {}
    for r in ranked.get("results", []):
        behind[r["node"]] = [n["id"] for n in r.get("also_removed") or []]
        verified = r.get("verified") or {}
        row: Dict[str, Any] = {"name": r["name"], "node": r["node"], "type": r["type"], "stats": r.get("stats"),
                               "worth": verified.get("worth", r["worth"]), "why": _advice_why(r, "it"),
                               "checked_with_full_calculation": bool(verified.get("ok") and verified.get("matches"))}
        if r.get("weapon_set"):
            row["weapon_set"] = r["weapon_set"]
        if r.get("also_removed"):
            row["also_removed"] = len(r["also_removed"])
        rows.append(row)
    own, helps = _split_party(rows, top, config,
                              lambda r: {"type": "deallocate", "nodes": [r["node"], *behind[r["node"]]]})
    return {"least_valuable": own, "helps_party": helps, "goals": goals}


@mcp.tool()
def analyze_build(metric: str = "CombinedDPS", top: int = 3, config: Optional[Dict[str, Any]] = None,
                  expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """One-call report on the open build, made only of PoB's own numbers (it runs
    build_warnings, fix_gaps, rank_items, rank_allocated and evaluate_scenarios and
    condenses them; nothing is changed or saved):

    * `warnings`: PoB's red-badge lines and what is below its cap or over-reserved.
    * `gaps`: each problem with what closes it (the smallest modifier an item or rune must
      add, and the best unallocated passive path), each with `why`.
    * `weakest_damage_type`: PoB's largest hit the build survives per damage type
      (`largest_hit_survived`; null: no limit) and the type with the smallest (`weakest`).
    * `weakest_items`: the `top` equipped items worth least, each re-checked with PoB's full
      calculation, with `why` (what the build loses without it) and `not_counted` (its lines
      PoB cannot read).
    * `wasted_passives`: the `top` allocated passives worth least, with `why`; one that
      changes none of the reported stats may be a wasted point, unless it helps allies or does
      something PoB does not count (read its `stats`). `worth` for both is the weighted percent
      score of `metric` and TotalEHP lost without the thing (equal weights; TotalEHP alone when
      the build has no `metric` of its own, as a support often has).
    * `helps_party`: items and passives that are worth as little to the build itself, but change
      what it gives allies or puts on enemies (`gives`, from PoB's party export). They are not
      weak: measure them for the carry with rank_party.
    * `scenarios`: `metric` and TotalEHP against PoB's mapping, boss, pinnacle and uber enemies.
    * `banners_in_game`, when PoB gets the build's banners wrong: the scenarios' stats and
      resistances that differ, as PoB shows them (`pob`) and with the banners as strong as in game
      (`in_game`). Tell the user both. The other parts of the report use PoB's banners.

    config: Configuration options for every part of this report, e.g. {"bannerPlanted": true}.
    A part PoB could not answer shows under `could_not_answer` with the reason. About 20 to 80 s.
    Apply a fix with edit_build; measure alternatives with compare_options or optimize_build.

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        if top < 1:
            raise ValueError("top is 1 or more")
        started = datetime.now()
        answer: Dict[str, Any] = {"source": "Path of Building", "metric": metric}
        failed: Dict[str, str] = {}
        unread: Dict[str, List[str]] = {}

        def part(name: str, call, shown) -> None:
            try:
                reply = call()
            except Exception as exc:  # noqa: BLE001 - one part failing must not drop the others
                failed[name] = f"{type(exc).__name__}: {exc}"
                return
            if isinstance(reply, dict) and "error" in reply:
                failed[name] = reply["error"]
                return
            answer.update(shown(reply))

        def ranked(kind: str, name: str, key: str) -> Callable[[Dict[str, Any]], Dict[str, Any]]:
            def shown(reply: Dict[str, Any]) -> Dict[str, Any]:
                if reply.get("helps_party"):
                    answer.setdefault("helps_party", {})[kind] = reply["helps_party"]
                if metric not in reply.get("goals", {metric: 1}):
                    answer["note"] = (f"{metric} is 0 for this build, so items and passives are ranked by TotalEHP "
                                      "alone. For a support, rank_party shows what its choices do for the carry")
                for row in reply[key] if kind == "items" else ():
                    if unread.get(row["slot"]):
                        row["why"] += "; PoB cannot read these lines of it, so what they do is not in this number"
                        row["not_counted"] = unread[row["slot"]]
                return {name: reply[key]}
            return shown

        def warned(reply: Dict[str, Any]) -> Dict[str, Any]:
            unread.update((i["slot"], i["lines"]) for i in reply.get("unread_item_lines") or [])
            return {"warnings": {"pob_lines": reply.get("warnings", []), "attention": reply.get("attention", [])}}

        part("warnings", lambda: build_warnings(config=config), warned)
        part("gaps", lambda: solve_tools.fix_gaps(config=config), lambda r: {"gaps": _advice_gaps(r)})
        part("weakest_damage_type", lambda: _advice_hits(config), lambda r: {"weakest_damage_type": r})
        part("weakest_items", lambda: _advice_items(top, metric, config), ranked("items", "weakest_items", "weakest"))
        part("wasted_passives", lambda: _advice_passives(top, metric, config),
             ranked("passives", "wasted_passives", "least_valuable"))

        def scenarios(reply: Dict[str, Any]) -> Dict[str, Any]:
            found: Dict[str, Any] = {"scenarios": {
                name: {k: row["stats"][k] for k in (metric, "TotalEHP") if k in row["stats"]}
                for name, row in reply["scenarios"].items()}}
            if reply.get("banners"):
                found["banners_in_game"] = {**reply["banners"], "scenarios": {
                    name: row["banners_in_game"] for name, row in reply["scenarios"].items()
                    if row.get("banners_in_game")}}
            return found
        part("scenarios", lambda: evaluate_scenarios(
            scenarios={name: {**(config or {}), **preset} for name, preset in SCENARIOS.items()},
            fields=list(dict.fromkeys([metric, "TotalEHP", *_RESISTS]))), scenarios)
        if failed:
            answer["could_not_answer"] = failed
        answer["seconds"] = round((datetime.now() - started).total_seconds(), 1)
        return answer
    return common._safe(run, expected_build=expected_build, build=build)
