"""``solve_for`` and ``fix_gaps``: how much is needed, and what closes a gap."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from .. import legality
from . import common, evaluate as evaluate_tools, rankings as rankings_tools
from .common import mcp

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


def _search_amount(wi: common.WhatIf, template: str, meets: Meets, max_amount: int) -> Dict[str, Any]:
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


def _confirm_amount(wi: common.WhatIf, template: str, meets: Meets, amount: int, max_amount: int) -> Dict[str, Any]:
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


def _solve(wi: common.WhatIf, template: str, meets: Meets, max_amount: int, verify: bool) -> Dict[str, Any]:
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
                                if k in common.HEADLINE and k in base and v != base[k] and k not in keep}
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
              config: Optional[Dict[str, Any]] = None, verify: bool = True,
    expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """How much of a modifier a build needs to reach a goal: the smallest whole
    amount of `modifier` at which PoB's `metric` reaches `target`. The modifier is added
    like a line in PoB's Configuration tab "Custom Modifiers", on a hidden copy of the
    build; no build is changed and nothing is saved.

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

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        template = _modifier_template(modifier)
        if not 1 <= max_amount <= MAX_SOLVE_AMOUNT:
            raise ValueError(f"max_amount is 1 to {MAX_SOLVE_AMOUNT}")
        keys = list(dict.fromkeys([metric] + ([target] if isinstance(target, str) else [])
                                  + list(fields or common.HEADLINE)))
        meets = _goal(metric, target, at_most)
        settings = evaluate_tools._config_settings(config)
        with common.Bridge(timeout=120.0) as bridge:
            with common.WhatIf(bridge.read(), fields=keys, bridge=bridge, config=settings or None) as wi:
                wi.full_dps = "FullDPS" in (metric, target)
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
        return common._clean(answer)
    return common._safe(run, expected_build=expected_build, build=build)


_RESIST_GAPS = ("Fire", "Cold", "Lightning", "Chaos")

_ATTRIBUTE_GAPS = (("Strength", "Str"), ("Dexterity", "Dex"), ("Intelligence", "Int"))

_POOL_GAPS = (("Spirit", "+# to Spirit"), ("Mana", "+# to maximum Mana"), ("Life", "+# to maximum Life"))


#: said when dropping groups changes none of the build's own numbers, as for a support's auras
_UNWEIGHED = ("some of these groups change none of the build's own numbers in PoB; what they give a party "
              "is not weighed")

#: the stats a dropped gem group is judged by
_GROUP_WORTH = ("CombinedDPS", "TotalEHP")


def _group_name(group: Dict[str, Any]) -> str:
    gems = " + ".join(g.get("name") or "?" for g in group.get("gems") or [])
    return f"{group['label']} ({gems})" if group.get("label") else gems


def _spirit_from_game(kind: Dict[str, Any], offset: float, spirit_free: float) -> None:
    """Judge the Spirit gap by the free Spirit the game shows: PoB's unreserved Spirit
    moved by `offset`, the difference between the two for the build as it is."""
    def meets(stats: Dict[str, Any]) -> bool:
        value = stats.get("SpiritUnreserved")
        return isinstance(value, (int, float)) and value + offset >= -1e-6
    kind["meets"] = meets
    kind["problem"] = lambda s: f"Spirit is {-spirit_free:g} short in game"


class _GroupDrops:
    """The build without one gem group (or several), by PoB's full calculation."""

    def __init__(self, wi: common.WhatIf, base: Dict[str, Any]) -> None:
        self.wi, self.base = wi, base
        self.groups = {g["index"]: g for g in getattr(wi, "groups", None) or []
                       if g.get("enabled", True) and g.get("gems")}
        self.main = getattr(wi, "main_group", None)
        self._seen: Dict[Tuple[int, ...], Dict[str, Any]] = {}

    def measure(self, sets: List[Tuple[int, ...]]) -> List[Dict[str, Any]]:
        todo = [s for s in dict.fromkeys(sets) if s not in self._seen]
        if todo:
            changes = [{"gems": [[g, k, False] for g in s for k in range(len(self.groups[g]["gems"]), 0, -1)]}
                       for s in todo]
            _, results = self.wi.check(changes)
            self._seen.update(zip(todo, results))
        return [self._seen[s] for s in sets]

    def cost(self, after: Dict[str, Any]) -> float:
        """Share of damage and TotalEHP lost, the two weighed the same."""
        lost = 0.0
        for stat in _GROUP_WORTH:
            before, now = self.base.get(stat), after.get(stat)
            if isinstance(before, (int, float)) and isinstance(now, (int, float)) and before > 0:
                lost += max(0.0, before - now) / before
        return lost

    def moved(self, after: Dict[str, Any]) -> Dict[str, Any]:
        return {k: {"after": v, "change": v - self.base[k]} for k, v in after.items()
                if k in common.HEADLINE and k != "SpiritUnreserved" and k != "Spirit" and k in self.base
                and isinstance(v, (int, float)) and isinstance(self.base[k], (int, float))
                and not evaluate_tools._same(v, self.base[k])}

    def rows(self, groups: List[int]) -> List[Dict[str, Any]]:
        """One row per group PoB could calculate without, the cheapest to lose first."""
        rows = []
        for g, result in zip(groups, self.measure([(g,) for g in groups])):
            if not result.get("ok"):
                continue
            after = result.get("out") or {}
            rows.append({"group": g, "gems": _group_name(self.groups[g]), "loses": self.moved(after),
                         "_cost": self.cost(after), "_after": after})
        rows.sort(key=lambda r: (r["_cost"], r["group"]))
        return rows


def _public(row: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in row.items() if not k.startswith("_")}


def _spirit_drops(drops: _GroupDrops, meets: Meets, top: int = 5) -> Dict[str, Any]:
    """Which gem groups to switch off to close the Spirit gap: what each frees and costs,
    those that close it on their own first; when none does, the cheapest set that does."""
    before = drops.base.get("SpiritUnreserved")
    rows = []
    for row in drops.rows([g for g in drops.groups if g != drops.main]):
        after = row["_after"].get("SpiritUnreserved")
        if not isinstance(after, (int, float)) or not isinstance(before, (int, float)) or after - before <= 1e-6:
            continue
        row.update(frees=after - before, closes=meets(row["_after"]))
        if any(g.get("name") == "Enduring Legacy" for g in drops.groups[row["group"]]["gems"]):
            row["note"] = "frees is PoB's figure; the game frees more for banners in Enduring Legacy"
        rows.append(row)
    rows.sort(key=lambda r: (not r["closes"], r["_cost"], r["frees"]))
    out: Dict[str, Any] = {"drop_groups": [_public(r) for r in rows[:top]]}
    if any(not r["loses"] for r in rows[:top]):
        out["drop_note"] = _UNWEIGHED
    if rows and not rows[0]["closes"]:
        chosen: List[int] = []
        for row in sorted(rows, key=lambda r: (r["_cost"] / r["frees"], -r["frees"])):
            chosen.append(row["group"])
            result = drops.measure([tuple(sorted(chosen))])[0]
            if result.get("ok") and meets(result.get("out") or {}):
                after = result["out"]
                out["drop_together"] = {"groups": sorted(chosen), "frees": after["SpiritUnreserved"] - before,
                                        "loses": drops.moved(after)}
                break
    return out


def _gem_group_gap(drops: _GroupDrops, limit: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The gap entry for more gem groups than PoB allows, with the cheapest ones to drop."""
    count, allowed = limit.get("count"), limit.get("allowed")
    if not allowed or count is None or count <= allowed:
        return None
    over = int(count - allowed)
    rows = drops.rows([g for g in limit.get("counted") or [] if g in drops.groups and g != drops.main])
    drop = rows[:over]
    entry: Dict[str, Any] = {
        "gap": "gem_groups", "problem": f"PoB counts {count:g} gem groups, at most {allowed:g} are allowed",
        "count": count, "allowed": allowed}
    granted = [g for g in limit.get("granted") or [] if g.get("group") in (limit.get("counted") or [])]
    if granted:
        entry["check_first"] = legality.granted_group_line(granted, over)
    cut = drop[-1]["_cost"] if drop else None
    tied = [r for r in rows if r["_cost"] == cut]
    certain = [r for r in drop if r["_cost"] != cut]
    if len(certain) + len(tied) > over:
        # PoB's numbers cannot choose between these, so neither does the answer
        entry["drop"] = [_public(r) for r in certain]
        entry["drop_any"] = {"pick": over - len(certain), "of": [_public(r) for r in tied],
                             "why": "PoB's damage and TotalEHP cannot tell these apart; choose by what each does"}
        drop = certain + tied[:over - len(certain)]
        others = [r for r in rows if r not in certain and r not in tied]
    else:
        entry["drop"] = [_public(r) for r in drop]
        others = rows[over:]
    entry["other_groups"] = [_public(r) for r in others[:3]]
    if any(not r["loses"] for r in drop):
        entry["drop_note"] = _UNWEIGHED
    if len(drop) > 1 and "drop_any" not in entry:
        result = drops.measure([tuple(sorted(r["group"] for r in drop))])[0]
        if result.get("ok"):
            entry["loses_together"] = drops.moved(result.get("out") or {})
    return entry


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
            "problem": lambda s, e=element, v=value, m=missing:
                f"{e} resistance is {s.get(v)}%, {s.get(m)}% below its cap"}
    for name, key in _ATTRIBUTE_GAPS:
        kinds[name.lower()] = {
            "stats": [key, "Req" + key], "meets": _goal(key, "Req" + key, False), "better": (key, True),
            "modifier": f"+# to {name}", "attribute": name,
            "problem": lambda s, n=name, k=key:
                f"{n} is {s.get(k)}, the build's gems and items need {s.get('Req' + k)}"}
    for pool, lever in _POOL_GAPS:
        unreserved = pool + "Unreserved"
        kinds[pool.lower()] = {
            "stats": [pool, unreserved], "meets": _goal(unreserved, 0, False), "better": (unreserved, True),
            "modifier": lever,
            "problem": lambda s, p=pool, u=unreserved: f"{p} is over-reserved (unreserved {s.get(u)})"}
    return kinds


@mcp.tool()
def fix_gaps(gaps: Optional[List[str]] = None, max_path_cost: int = 3, passives: int = 3,
             config: Optional[Dict[str, Any]] = None, verify: bool = True,
             spirit_free: Optional[float] = None,
    expected_build: str = "", build: str = "") -> Dict[str, Any]:
    """What closes a build's gaps: resistances below their cap, Strength, Dexterity
    or Intelligence below what its gems and items need, and Spirit, Mana or Life pools
    reserved past zero. For each gap PoB shows, it answers two ways, all measured by PoB
    on a hidden copy (no build is changed and nothing is saved):

    * `modifier`: the smallest amount of the matching modifier that closes it ("+#% to
      Fire Resistance", "+# to Strength", "+# to Spirit", ...), found like solve_for: what
      an item, rune or other source must add. `together` has "+#% to all Elemental
      Resistances" / "+# to all Attributes" when two or more such gaps are open.
    * `passives`: unallocated Normal and Notable passives within `max_path_cost` points
      whose whole path helps most per point (attribute nodes set to the attribute
      needed), how far each gets (`after`), whether it closes the gap (`closes`), and the
      other headline stats it moves. `passives` caps the rows per gap.

    Two more answers, by PoB's full calculation with each gem group left out in turn: a
    Spirit gap lists the groups to switch off (`drop_groups`, or `drop_together` when no
    single one is enough), and more gem groups than PoB allows is a gap of its own
    (`gem_groups`) with the groups that cost least damage and TotalEHP to drop.

    spirit_free: the free Spirit the game shows, when it differs from PoB's (PoB charges
    too little for some skills, such as banners in Enduring Legacy). Negative: how much
    Spirit you are short. The Spirit gap is then judged by this number.
    gaps: which to check, any of fire, cold, lightning, chaos, strength, dexterity,
    intelligence, spirit, mana, life, gem_groups (default all). config: as evaluate_many.
    verify: each modifier answer and the best passive of each gap are re-checked with
    PoB's full calculation (see solve_for and evaluate_many).

    expected_build: name or path of the build that must be open; refuses if another one is.
    build: a path in PoB's build folder to work on instead of the open build (it is not opened on screen).
    """
    def run() -> Dict[str, Any]:
        kinds = _gap_kinds()
        names = list(kinds) + ["gem_groups"]
        asked = [g.strip().lower() for g in (gaps or names)]
        bad = [g for g in asked if g not in names]
        if bad:
            raise ValueError(f"unknown gap {', '.join(bad)}; use {', '.join(names)}")
        wanted = [g for g in asked if g in kinds]
        if spirit_free is not None and "spirit" not in wanted:
            raise ValueError("spirit_free is used by the spirit gap: include spirit in gaps")
        if max_path_cost < 0:
            raise ValueError("max_path_cost is 0 (no passives) or more")
        gap_stats = [s for g in wanted for s in kinds[g]["stats"]]
        keys = list(dict.fromkeys(gap_stats + list(common.HEADLINE)))
        settings = evaluate_tools._config_settings(config)
        started = datetime.now()
        with common.Bridge(timeout=120.0) as bridge:
            with common.WhatIf(bridge.read(), fields=keys, bridge=bridge, config=settings or None) as wi:
                fast_base = dict(wi.base)
                full_base, _ = wi.check([])
                base = full_base or fast_base
                groups = getattr(wi, "groups", None) or []
                legacy = "spirit" in wanted and rankings_tools._has_legacy(groups)
                game: Dict[str, Any] = {}
                if spirit_free is not None:
                    if "SpiritUnreserved" not in base:
                        raise ValueError("PoB reports no Spirit for this build, so spirit_free cannot be compared")
                    offset = spirit_free - base["SpiritUnreserved"]
                    _spirit_from_game(kinds["spirit"], offset, spirit_free)
                    game = {"in_game_free": spirit_free, "pob_free": base["SpiritUnreserved"]}
                drops = _GroupDrops(wi, base)
                found = [g for g in wanted if all(s in base for s in kinds[g]["stats"])
                         and not kinds[g]["meets"](base)]
                answer: Dict[str, Any] = {"source": "Path of Building",
                                          "base": {k: base[k] for k in gap_stats if k in base}}
                unread = [g for g in wanted if not all(s in base for s in kinds[g]["stats"])]
                if unread:
                    answer["not_reported"] = unread
                differs = {k: {"fast": fast_base.get(k), "full": base.get(k)} for k in gap_stats
                           if k in base and not evaluate_tools._same(fast_base.get(k), base[k])}
                if differs:
                    answer["fast_differs"] = {"note": "PoB's fast calculation of the build differs from its full one "
                                                      "for these stats; gaps are read from the full one",
                                              "fields": differs}
                if game:
                    answer["spirit"] = dict(game, note="the spirit gap is judged by the game's number; every other "
                                                       "number is PoB's own")
                if legacy:
                    answer["spirit_warning"] = rankings_tools._ENDURING_LEGACY + (
                        "" if spirit_free is not None else " Give spirit_free, the free Spirit the game shows, to "
                                                           "have the gap judged by the game.")
                crowded = None
                if "gem_groups" in asked and drops.groups:
                    try:
                        crowded = _gem_group_gap(drops, wi.gem_groups())
                    except common.PoBCalcError as exc:
                        answer.setdefault("not_reported", []).append("gem_groups")
                        answer["gem_groups_note"] = (f"the running bridge cannot check the gem group limit ({exc}); "
                                                     "restart Path of Building (pob2-mcp restart)")
                if not found and not crowded:
                    answer.update(gaps=[], note="no gap found among: " + ", ".join(asked) if spirit_free is not None
                                  else "PoB shows none of these gaps: " + ", ".join(asked))
                    return common._clean(answer)
                rows: Dict[str, Dict[str, Any]] = {}
                for g in found:
                    kind = kinds[g]
                    rows[g] = {"gap": g, "problem": kind["problem"](base),
                               "stats": {s: base[s] for s in kind["stats"]},
                               "modifier": _gap_solve(_solve(wi, kind["modifier"], kind["meets"],
                                                             MAX_SOLVE_AMOUNT // 10, verify), kind["stats"], base)}
                if "spirit" in rows:
                    rows["spirit"].update(_spirit_drops(drops, kinds["spirit"]["meets"]))
                together = []
                for label, members, lever in (
                        ("elemental", [g for g in found if kinds[g].get("element")],
                         "+#% to all Elemental Resistances"),
                        ("attributes", [g for g in found if kinds[g].get("attribute")], "+# to all Attributes")):
                    if len(members) >= 2:
                        def meets_all(stats: Dict[str, Any], members: List[str] = members) -> bool:
                            return all(kinds[m]["meets"](stats) for m in members)
                        keep = [s for m in members for s in kinds[m]["stats"]]
                        together.append({"gaps": members, "modifier": _gap_solve(
                            _solve(wi, lever, meets_all, MAX_SOLVE_AMOUNT // 10, verify), keep, base)})
                if found and max_path_cost and passives > 0:
                    _gap_passives(bridge, wi, kinds, found, rows, fast_base, max_path_cost, passives, verify)
        answer["gaps"] = list(rows.values()) + ([crowded] if crowded else [])
        if together:
            answer["together"] = together
        answer["note"] = ("a modifier amount is what an item, rune or other source must add (find_mods lists "
                          "mods that grant it); apply a passive path with edit_build")
        answer["seconds"] = round((datetime.now() - started).total_seconds(), 1)
        return common._clean(answer)
    return common._safe(run, expected_build=expected_build, build=build)


def _gap_passives(bridge: common.LiveBridge, wi: common.WhatIf, kinds: Dict[str, Dict[str, Any]], found: List[str],
                  rows: Dict[str, Dict[str, Any]], base: Dict[str, Any], max_path_cost: int,
                  per_gap: int, verify: bool) -> None:
    """Measure every reachable Normal and Notable passive's path once, then pick the best
    per gap; paths with an attribute node are measured again with it set to each
    attribute a gap needs. The best passive of each gap is re-checked with the full calculation."""
    candidates, found_paths = rankings_tools._reachable(bridge, ["Normal", "Notable"], max_path_cost)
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
                                  if k in common.HEADLINE and k in base and v != base[k] and k not in kind["stats"]}}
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
            diff = {k: {"fast": fast.get(k), "full": full.get(k)} for k in stats if not evaluate_tools._same(fast.get(k), full.get(k))}
            top["verified"] = {"ok": True, "matches": not diff, "closes": kinds[g]["meets"](full)}
            if diff:
                top["verified"]["differences"] = diff
