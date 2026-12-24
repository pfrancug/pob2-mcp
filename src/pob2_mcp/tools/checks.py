"""Check tools: warnings, where a number comes from, scenarios, Configuration audit and the
one-call analysis."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from .. import legality
from . import build as build_tools, common, rankings as rankings_tools, solve as solve_tools
from .common import mcp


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

    `attention` lists the resistances below their cap, the pools with nothing unreserved,
    two supports of the same family on one skill (PoB silently counts only one), supports that
    do nothing, item lines and custom modifiers PoB cannot read (`unread_item_lines`,
    `custom_modifiers`; PoB leaves them out of every number), and quest reward passives not
    taken, so the problems are easy to spot. The open build is not changed.
    """
    def run() -> Dict[str, Any]:
        answer = common._request("look_warnings")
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
    return common._safe(run)


@mcp.tool()
def explain_stat(stat: str = "", skill: str = "", group: int = 0, minion: bool = False, limit: int = 6,
                 max_rows: int = 40, buff_mode: str = "") -> Dict[str, Any]:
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
    return common._safe(run)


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
        keys = list(fields) if fields else list(common.HEADLINE)
        with common.Bridge(timeout=120.0) as bridge:
            xml = bridge.read()
            rows: Dict[str, Any] = {}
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
        first = next(iter(rows.values()))["stats"]
        for index, row in enumerate(rows.values()):
            if index:
                row["vs_first"] = {k: {"after": v, "change": v - first[k]} for k, v in row["stats"].items()
                                   if k in first and v != first[k]}
        return {"source": "Path of Building", "scenarios": rows}
    return common._safe(run)


@mcp.tool()
def audit_config(limit: int = 80) -> Dict[str, Any]:
    """What the open build's Configuration tab assumes: every option that differs from PoB's
    default (enemy type and level, charges, conditions, ...) with its
    value and default, grouped by section, so a number is not read without knowing what it
    was measured against. `enemy` lists every enemy option with a value PoB applies (level,
    resistances, armour, damage, ...): `filled_in_by_pob` marks the ones PoB fills in itself from
    the enemy type and level, `is_default` those nobody changed. `custom_modifiers` has the
    typed-in modifiers, with the lines PoB cannot read in `not_read`. The build is not changed."""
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
        return answer
    return common._safe(run)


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
    ranked = rankings_tools.rank_items(config=config, verify=0, goals=goals)
    if "error" in ranked:
        return ranked
    weakest = [r["slot"] for r in ranked.get("results", [])[::-1][:top]]
    if not weakest:
        return {"weakest": []}
    checked = rankings_tools.rank_items(slots=weakest, config=config, verify=len(weakest), goals=goals)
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
    ranked = rankings_tools.rank_allocated(config=config, limit=top, verify=top, goals=_advice_goals(metric))
    if "error" in ranked:
        return ranked
    rows = []
    for r in ranked.get("results", []):
        verified = r.get("verified") or {}
        row: Dict[str, Any] = {"name": r["name"], "node": r["node"], "type": r["type"], "stats": r.get("stats"),
                               "worth": verified.get("worth", r["worth"]), "why": _advice_why(r, "it"),
                               "checked_with_full_calculation": bool(verified.get("ok") and verified.get("matches"))}
        if r.get("weapon_set"):
            row["weapon_set"] = r["weapon_set"]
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
      changes none of the reported stats may be a wasted point, unless it helps allies or does
      something PoB does not count (read its `stats`). `worth` for both is the weighted percent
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
        part("gaps", lambda: solve_tools.fix_gaps(config=config), lambda r: {"gaps": _advice_gaps(r)})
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
    return common._safe(run)
