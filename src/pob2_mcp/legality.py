"""Is a build the search made allowed? Reads what Path of Building flags about it.

The bridge returns PoB's own warning lines for a build (its red "Warnings" badge) and the
supports of one family that share a socket group (``lua/checks.lua``). A search compares
them with the lines the build already had: a change may not add a problem or make one
worse. Nothing is calculated here; the lines and the numbers in them are PoB's.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .pairing import pair

#: lines that say something worth knowing but do not make a build impossible
_INFO = (re.compile(r"passives available$"), re.compile(r"exceeds? in game limit$", re.I))
#: lines `requirements=False` lets through (optimize_*'s keep_requirements)
_REQUIREMENT = re.compile(r"^(You do not meet the (Strength|Dexterity|Intelligence) requirement|"
                          r"Your unreserved Spirit is negative)")
#: PoB's lines with an amount: how far over the limit the build is
_GROUPS = re.compile(r"^(You have too many gem groups allocated)\. Max allowed is (\d+)\. You have (\d+)")
_CHARMS = re.compile(r"^(Enabled charms exceed available charm slots) \((\d+) enabled, (\d+) available\)")
_WEAPON_SET = re.compile(r"^You have allocated (\d+) (too many weapon set \d+ passives)")
_LINEAGE = re.compile(r"^(You have too many .+ lineage support gems allocated)")
_COST = re.compile(r"^(You do not have enough .+ to use): (.*)$")


def _read(line: str) -> Tuple[str, int]:
    """What a warning line is about, and how far over the limit it says the build is."""
    found = _GROUPS.match(line)
    if found:
        return found[1], int(found[3]) - int(found[2])
    found = _CHARMS.match(line)
    if found:
        return found[1], int(found[2]) - int(found[3])
    found = _WEAPON_SET.match(line)
    if found:
        return found[2], int(found[1])
    found = _REQUIREMENT.match(line) or _LINEAGE.match(line)
    if found:
        return found[1], 0
    found = _COST.match(line)
    if found:
        return found[1], len(found[2].split(", "))
    return line, 0


def family_line(entry: Mapping[str, Any]) -> str:
    where = f"group {entry.get('group')}" + (f" ({entry['label']})" if entry.get("label") else "")
    return (f"{' and '.join(entry.get('supports') or [])} are the same kind of support in {where}: "
            "only one of them works")


def gem_group_excess(warnings: Iterable[str]) -> Optional[int]:
    """How far over the gem group limit PoB's own warning line says the build is."""
    for line in warnings:
        said = _GROUPS.search(line)
        if said:
            return int(said.group(3)) - int(said.group(2))
    return None


def granted_group_line(granted: Sequence[Mapping[str, Any]], over: Optional[int]) -> str:
    """Said next to PoB's "too many gem groups" line: which of them may not count in game.
    `over` is how many groups too many PoB counts (None when that is not known)."""
    named = "; ".join(f"group {g.get('group')} ({g.get('granted')}, granted by an item or passive, holding "
                      f"{', '.join(g.get('gems') or [])})" for g in granted)
    if over is not None and over > len(granted):
        return (f"the gem group limit also counts {named}, which the game may not count; the build is over the "
                "limit without that too")
    return (f"the gem group limit may be a false alarm: PoB also counts {named}. Check in game whether the skill "
            "panel shows a free slot")


def lines(flags: Optional[Mapping[str, Any]]) -> List[str]:
    """Everything flagged about a build, as readable lines."""
    if not flags:
        return []
    out = [str(w) for w in flags.get("warnings") or []]
    if flags.get("granted_groups_counted"):
        out.append(granted_group_line(flags["granted_groups_counted"], gem_group_excess(out)))
    return out + [family_line(f) for f in flags.get("same_family") or []]


def share_family(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """Do two supports exclude each other on one skill (the same one, or a family in common)?"""
    if str(a.get("name") or "").lower() == str(b.get("name") or "").lower():
        return True
    return bool(set(a.get("families") or []) & set(b.get("families") or []))


class Checker:
    """Compares a changed build's flags with those of the build as it was."""

    def __init__(self, base: Optional[Mapping[str, Any]], requirements: bool = True) -> None:
        self.base = base
        self.requirements = requirements
        self._had: Dict[str, int] = {}
        for line in (base or {}).get("warnings") or []:
            key, amount = _read(str(line))
            self._had[key] = max(amount, self._had.get(key, amount))
        self._families = {(f.get("group"), f.get("family")): len(f.get("supports") or [])
                          for f in (base or {}).get("same_family") or []}

    @property
    def available(self) -> bool:
        """False when the bridge does not say what PoB flags (older than this feature)."""
        return self.base is not None and "error" not in self.base

    def _new(self, flags: Optional[Mapping[str, Any]]) -> List[str]:
        out = []
        for line in (flags or {}).get("warnings") or []:
            key, amount = _read(str(line))
            if key not in self._had or amount > self._had[key]:
                out.append(str(line))
        return out

    def _allowed(self, line: str) -> bool:
        return any(p.search(line) for p in _INFO) or (not self.requirements and bool(_REQUIREMENT.match(line)))

    def problems(self, flags: Optional[Mapping[str, Any]]) -> List[str]:
        """What the change broke: new or worse lines that make the build not allowed."""
        if not self.available:
            return []
        if flags and flags.get("error"):
            return [f"PoB could not check the build: {flags['error']}"]
        out = [line for line in self._new(flags) if not self._allowed(line)]
        out += [family_line(f) for f in (flags or {}).get("same_family") or []
                if len(f.get("supports") or []) > self._families.get((f.get("group"), f.get("family")), 0)]
        return out

    def remarks(self, flags: Optional[Mapping[str, Any]]) -> List[str]:
        """New lines that do not make the build impossible (e.g. a damage cap reached)."""
        return [line for line in self._new(flags) if self._allowed(line)] if self.available else []


def _added(before: Iterable[Mapping[str, Any]], after: Iterable[Mapping[str, Any]],
           keys: Sequence[str], was: Mapping[int, int]) -> List[Mapping[str, Any]]:
    """The entries of `after` that `before` does not have, compared by `keys` and how often they
    occur. The group only decides which one to name; `was` gives the number it had before."""
    left = [dict(entry) for entry in before]

    def same(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
        return (all(a.get(k) == b.get(k) for k in keys)
                and len(a.get("supports") or []) <= len(b.get("supports") or []))

    def there(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
        return same(a, b) and (was.get(a.get("group")) if was else a.get("group")) == b.get("group")

    new = []
    for entry in sorted(after, key=lambda e: not any(there(e, b) for b in left)):
        match = next((b for b in left if there(entry, b)), None)
        match = match or next((b for b in left if same(entry, b)), None)
        if match is None:
            new.append(entry)
        else:
            left.remove(match)
    return sorted(new, key=lambda e: e.get("group") or 0)


def _old_numbers(before: Mapping[str, Any], after: Mapping[str, Any]) -> Dict[int, int]:
    """The number each skill group had before a change, by its number after it: PoB drops the groups
    of an item that is gone, and those behind them move up. Empty when the bridge does not list them."""
    old, new = before.get("groups") or [], after.get("groups") or []
    pairs = pair(old, new, loosely=lambda name: "|".join(str(name).split("|")[:4]))  # with its first gem
    return {j + 1: i + 1 for i, j in pairs if i is not None and j is not None}


def new_problems(before: Optional[Mapping[str, Any]], after: Optional[Mapping[str, Any]],
                 idle_reasons: Mapping[str, str], tried: bool = False) -> List[str]:
    """What an edit broke, in plain words: PoB's warnings that are new or worse, supports that
    now do nothing and skills PoB now switches off. `before` and `after` are the ``flags`` of a
    calculation; `idle_reasons` says in words why PoB counts nothing for a gem. Groups have the
    numbers they have after the edit; when the change was only `tried`, those of the build as it is."""
    checker = Checker({k: v for k, v in before.items() if k != "same_family"} if before else before)
    if not checker.available:
        return []
    now = after or {}
    was = _old_numbers(before, now)

    def shown(entries: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
        if not (tried and was):
            return [dict(e) for e in entries]
        return [{**e, "group": was.get(e["group"], f"{e['group']} (new)")} for e in entries]

    out = checker.problems({k: v for k, v in now.items() if k != "same_family"})
    out += [family_line(f) for f in shown(_added(before.get("same_family") or [], now.get("same_family") or [],
                                                 ("family",), was))]
    idle = [[g for g in flags.get("idle_gems") or [] if g.get("reason") in ("cannot_apply", "unsupported")]
            for flags in (before, now)]
    out += [f"{g['gem']} in group {g['group']} does nothing: {idle_reasons[g['reason']]}"
            for g in shown(_added(*idle, ("gem", "reason"), was))]
    out += [f"PoB switched {s['skill']} (group {s['group']}) off: {s['reason']}"
            for s in shown(_added(before.get("skills_off") or [], now.get("skills_off") or [],
                                  ("skill", "reason"), was))]
    return list(dict.fromkeys(out))  # one gem can have several skills of one name


__all__ = ["Checker", "family_line", "granted_group_line", "lines", "new_problems", "share_family"]
