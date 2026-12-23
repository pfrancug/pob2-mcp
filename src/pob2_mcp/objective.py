"""Goals and limits for ranking: what "better" means when more than one stat matters.

A ranking normally follows one PoB stat (``metric``). ``goals`` replace it with a
weighted score: each goal stat's percent change against the build as it is now,
times its weight, summed (``{"CombinedDPS": 1, "TotalEHP": 0.5}``; a negative weight
means less is better). ``{"mapping": 1}`` stands for the ready-made :data:`MAPPING` goals. ``limits`` are conditions a change must keep, e.g. resistances
capped or life above a value. Every number compared here is PoB's own; this module
only weighs and compares them.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Mapping, Optional, Union

_KINDS = ("at_least", "at_most", "max_drop", "max_drop_percent")
#: the ready-made goal {"mapping": 1}: how fast the main skill clears, as PoB shows it. Pierce
#: is left out: PoB counts "all targets" as 100, which would outweigh everything else
MAPPING = {"CombinedDPS": 1, "AreaOfEffectRadiusMetres": 1, "ProjectileCount": 0.25, "ChainMax": 0.1,
           "EffectiveMovementSpeedMod": 2}
_ELEMENTS = {"fire": "Fire", "cold": "Cold", "lightning": "Lightning", "chaos": "Chaos"}
_CAPPED = {"elemental": ["Fire", "Cold", "Lightning"], "resistances": ["Fire", "Cold", "Lightning"],
           "all": ["Fire", "Cold", "Lightning", "Chaos"]}

Number = Union[int, float]


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def endless_damage(stat: str, value: Any) -> bool:
    """True for an infinite damage per second: a flaw in PoB's numbers (it divides by an attack
    time of 0 for some minions), which says nothing about which change is better. Other stats
    may be infinite for good reasons, e.g. the largest hit taken of a damage type one is immune to."""
    return stat.endswith("DPS") and isinstance(value, float) and math.isinf(value)


def _minus(value: Number, base: Number) -> float:
    """value - base, where two "no limit" (infinite) values are equal."""
    return 0.0 if value == base else value - base


def _percent(value: Number, base: Number) -> float:
    change = _minus(value, base)
    return change if math.isinf(change) else change / abs(base) * 100


class Limit:
    """One condition a change must keep. ``bound`` is a number or another PoB stat."""

    def __init__(self, stat: str, kind: str, bound: Union[Number, str], name: str = ""):
        self.stat, self.kind, self.bound, self.name = stat, kind, bound, name

    def label(self) -> str:
        if self.name:
            return self.name
        words = {"at_least": "at least", "at_most": "at most", "max_drop": "may drop at most",
                 "max_drop_percent": "may drop at most"}[self.kind]
        tail = "%" if self.kind == "max_drop_percent" else ""
        return f"{self.stat} {words} {self.bound}{tail}"

    def stats(self) -> List[str]:
        return [self.stat] + ([self.bound] if isinstance(self.bound, str) else [])

    def floor_or_ceiling(self, stats: Mapping[str, Any], base: Mapping[str, Any]) -> Optional[float]:
        """The value `stat` must stay on the right side of, for these stats."""
        if self.kind == "max_drop":
            return base[self.stat] - float(self.bound)
        if self.kind == "max_drop_percent":
            return base[self.stat] - abs(base[self.stat]) * float(self.bound) / 100
        bound = stats.get(self.bound, base.get(self.bound)) if isinstance(self.bound, str) else self.bound
        return float(bound) if _number(bound) else None

    def upper(self) -> bool:
        return self.kind == "at_most"

    def holds(self, value: Any, line: Optional[float]) -> bool:
        if not _number(value) or line is None:
            return False
        return value <= line if self.upper() else value >= line


class Objective:
    """What a ranking optimises (`metric`, or weighted `goals`) and must keep (`limits`)."""

    def __init__(self, metric: Optional[str], goals: Optional[Dict[str, Number]], limits: List[Limit]):
        self.metric = metric
        self.goals = goals or {}
        self.limits = limits
        self._base_breaks: List[int] = []
        #: goals of a preset, dropped by :meth:`check` when the build does not have the stat
        self.optional: set = set()
        self.left_out: List[str] = []
        #: damage stats PoB gave as infinite for a change (such changes are never ranked)
        self.endless: List[str] = []

    @classmethod
    def parse(cls, metric: Optional[str], goals: Optional[Mapping[str, Any]] = None,
              limits: Optional[Iterable[Any]] = None) -> "Objective":
        clean_goals: Dict[str, Number] = {}
        preset: Dict[str, Number] = {}
        if goals:
            if not isinstance(goals, Mapping):
                raise ValueError('goals is {"stat": weight}, e.g. {"CombinedDPS": 1, "TotalEHP": 0.5}')
            for stat, weight in goals.items():
                if not _number(weight):
                    raise ValueError(f"goal {stat}: the weight must be a number (negative means less is better)")
                if str(stat).strip().lower() == "mapping":
                    preset = {s: w * weight for s, w in MAPPING.items() if weight and s not in goals}
                elif weight:
                    clean_goals[str(stat)] = weight
            clean_goals.update(preset)
            if not clean_goals:
                raise ValueError("goals need at least one stat with a weight other than 0")
        parsed: List[Limit] = []
        if limits is not None and not isinstance(limits, (list, tuple)):
            limits = [limits]
        for i, entry in enumerate(limits or [], 1):
            parsed += cls._parse_limit(i, entry)
        objective = cls(metric, clean_goals, parsed)
        objective.optional = set(preset)
        return objective

    @staticmethod
    def _parse_limit(i: int, entry: Any) -> List[Limit]:
        if not isinstance(entry, Mapping):
            raise ValueError(f'limit {i} must be an object, e.g. {{"stat": "Life", "at_least": 4000}} or '
                             '{"capped": "elemental"}')
        if "capped" in entry:
            unknown = set(entry) - {"capped"}
            if unknown:
                raise ValueError(f"limit {i}: capped takes no other keys ({', '.join(sorted(unknown))})")
            which = entry["capped"]
            if which is True:
                which = "elemental"
            if isinstance(which, str) and which.strip().lower() in _CAPPED:
                elements = _CAPPED[which.strip().lower()]
            else:
                names = [which] if isinstance(which, str) else which
                if not isinstance(names, (list, tuple)) or not names:
                    raise ValueError(f'limit {i}: capped is "elemental", "all" or a list such as ["Fire", "Cold"]')
                elements = []
                for name in names:
                    element = _ELEMENTS.get(str(name).strip().lower().replace("resistance", "").replace("resist", ""))
                    if not element:
                        raise ValueError(f"limit {i}: {name} is not Fire, Cold, Lightning or Chaos")
                    elements.append(element)
            # PoB's own "missing to the cap" figure: 0 means capped
            return [Limit(f"Missing{e}Resist", "at_most", 0, f"{e} resistance capped")
                    for e in dict.fromkeys(elements)]
        stat = entry.get("stat")
        if not isinstance(stat, str) or not stat.strip():
            raise ValueError(f"limit {i} needs a stat (a PoB stat name such as Life or FireResist) or capped")
        kinds = [k for k in _KINDS if k in entry]
        unknown = set(entry) - {"stat", *_KINDS}
        if unknown:
            raise ValueError(f"limit {i}: unknown key(s) {', '.join(sorted(unknown))}; use stat with one of "
                             f"{', '.join(_KINDS)}, or capped")
        if not kinds:
            raise ValueError(f"limit {i} ({stat}) needs one of {', '.join(_KINDS)}")
        out = []
        for kind in kinds:
            bound = entry[kind]
            if kind in ("max_drop", "max_drop_percent"):
                if not _number(bound) or bound < 0:
                    raise ValueError(f"limit {i}: {kind} is a number, 0 or more")
            elif not (_number(bound) or (isinstance(bound, str) and bound.strip())):
                raise ValueError(f"limit {i}: {kind} is a number or a PoB stat name")
            out.append(Limit(stat.strip(), kind, bound.strip() if isinstance(bound, str) else bound))
        return out

    # -- setup -----------------------------------------------------------------------

    @property
    def weighted(self) -> bool:
        return bool(self.goals)

    @property
    def active(self) -> bool:
        """True when goals or limits change how results are ranked."""
        return bool(self.goals or self.limits)

    def keys(self, fields: Iterable[str]) -> List[str]:
        """The stats PoB must report: the metric or goals, every limit's stats, then `fields`."""
        head = list(self.goals) if self.goals else ([self.metric] if self.metric else [])
        for limit in self.limits:
            head += limit.stats()
        return list(dict.fromkeys(head + list(fields)))

    @property
    def full_dps(self) -> bool:
        """True when the metric, a goal or a limit is PoB's Full DPS."""
        return "FullDPS" in self.keys([])

    def check(self, base: Mapping[str, Any]) -> None:
        """Refuse stats PoB does not report for this build, and note limits it already breaks."""
        for stat in [s for s in self.goals if s in self.optional]:
            value = base.get(stat)
            if not _number(value) or not value or endless_damage(stat, value):
                del self.goals[stat]
                self.left_out.append(stat)
        if self.optional and not self.goals:
            raise ValueError(f"the build has none of the mapping stats ({', '.join(MAPPING)}); name goals yourself")
        missing = [s for s in self.keys([]) if not _number(base.get(s))]
        if not self.weighted and self.metric and self.metric in missing:
            raise ValueError(f"PoB has no stat {self.metric} for this build; try CombinedDPS, TotalEHP, Life or "
                             "EnergyShield")
        if missing:
            raise ValueError(f"PoB has no stat {', '.join(missing)} for this build; use get_stats with "
                             "fields=[\"*\"] to see the stat names")
        endless = [s for s in ([self.metric] if not self.weighted and self.metric else list(self.goals))
                   if endless_damage(s, base[s])]
        if endless:
            raise ValueError(f"PoB gives an infinite {', '.join(endless)} for this build as it is, so no change can "
                             "be measured by it; use another stat")
        zero = [s for s in self.goals if not base[s]]
        if zero:
            raise ValueError(f"{', '.join(zero)} is 0 for this build, so a percent change cannot be weighed; "
                             "use a stat the build has, or a limit")
        self._base_breaks = [i for i, limit in enumerate(self.limits)
                             if not limit.holds(base[limit.stat], limit.floor_or_ceiling(base, base))]

    # -- per trial ----------------------------------------------------------------------

    def score(self, stats: Mapping[str, Any], base: Mapping[str, Any]) -> float:
        """Weighted percent change against base (goals), or the metric's change."""
        if not self.weighted:
            if not self.metric:
                return 0.0
            value = stats.get(self.metric, base.get(self.metric))
            if self._endless(self.metric, value):
                return float("-inf")
            return _minus(value, base[self.metric]) if _number(value) else float("-inf")
        total = 0.0
        for stat, weight in self.goals.items():
            value = stats.get(stat, base[stat])
            if not _number(value) or self._endless(stat, value):
                return float("-inf")
            total += weight * _percent(value, base[stat])
        return float("-inf") if math.isnan(total) else round(total, 4)

    def _endless(self, stat: str, value: Any) -> bool:
        if not endless_damage(stat, value):
            return False
        if stat not in self.endless:
            self.endless.append(stat)
        return True

    def breaks(self, stats: Mapping[str, Any], base: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """The limits these stats break. A limit the build already breaks only asks that the
        change does not make it worse."""
        out = []
        for i, limit in enumerate(self.limits):
            value = stats.get(limit.stat, base.get(limit.stat))
            line = limit.floor_or_ceiling(stats, base)
            if i in self._base_breaks:
                line = base[limit.stat] if line is None else (max(line, base[limit.stat]) if limit.upper()
                                                              else min(line, base[limit.stat]))
            if not limit.holds(value, line):
                out.append({"limit": limit.label(), "value": value, "needed": line})
        return out

    def summary(self, base: Mapping[str, Any]) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        if self.goals:
            out["goals"] = dict(self.goals)
            if self.left_out:
                out["left_out"] = {"stats": list(self.left_out),
                                   "why": "the build has no such number (or 0), so it cannot be weighed"}
            out["score"] = ("sum of each goal stat's percent change against the build as it is now, "
                            "times its weight")
        elif self.metric:
            out["metric"] = self.metric
        if self.limits:
            out["limits"] = [limit.label() for limit in self.limits]
            broken = [self.limits[i] for i in self._base_breaks]
            if broken:
                out["already_broken"] = [
                    {"limit": limit.label(), "value": base[limit.stat],
                     "note": "the build breaks this now; a change only has to not make it worse"}
                    for limit in broken]
        return out
