"""Many trials measured with PoB's fast calculator; used by ``evaluate_many``, the rankings
and the optimisers."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Dict, List, Optional

from .. import item_labels, live_edit
from ..api import Build
from ..exceptions import PoB2Error
from ..live_validate import resolve_gem
from ..objective import Objective
from . import build as build_tools, changes as changes_tools, common

#: most trials one evaluate_many call accepts
MAX_TRIALS = 1000

#: most candidates one rank_* call measures (PoB's lookups return at most 5000)
MAX_RANK_TRIALS = 5000

_TRIAL_KEYS = {"name", "allocate", "weapon_set", "deallocate", "attributes", "gems", "new_groups", "item",
               "remove_item", "anoint", "mods", "config"}


def _label_items(bridge: common.Bridge, xml: str, lua_trials: List[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
    """Put lost labels and rolls back into the trials' item texts, as edit_build does, so a
    trial measures what the edit would give. Returns the notes per trial (from 0)."""
    notes: Dict[int, Dict[str, Any]] = {}
    items = [(i, trial["item"]) for i, trial in enumerate(lua_trials) if trial.get("item")]
    if not items:
        return notes
    build, lookup = Build.loads(xml), item_labels.pob_lookup(bridge)
    for i, item in items:
        item["text"], note = item_labels.complete(item["text"], live_edit.item_originals(build, item["slot"]), lookup)
        if note:
            notes[i] = note
    for (i, _), found in zip(items, item_labels.unread(bridge, [item["text"] for _, item in items])):
        if found:
            notes.setdefault(i, {}).update(found)
    return notes


def _gem_change(bridge: common.Bridge, index: int, entry: Any) -> List[Any]:
    """One `gems` entry as the bridge takes it: group, slot, gem id ("" removes, True keeps
    the gem that is there), then level and quality when given."""
    if not isinstance(entry, dict) or "group" not in entry or "slot" not in entry:
        raise ValueError(f"trial {index}: each gem change needs group, slot and gem (a name, or null to remove)")
    unknown = sorted(set(entry) - {"group", "slot", "gem", "level", "quality"})
    if unknown:
        raise ValueError(f"trial {index}: a gem change has no {', '.join(unknown)}; use group, slot, gem, level "
                         "and quality")
    level, quality = entry.get("level"), entry.get("quality")
    if "gem" not in entry and level is None and quality is None:
        raise ValueError(f"trial {index}: give the gem change a gem (a name, or null to remove), a level or a quality")
    if quality is not None and (isinstance(quality, bool) or int(quality) != quality or quality < 0):
        raise ValueError(f"trial {index}: quality is a whole number, 0 or more")
    gem: Any = True
    if "gem" in entry:
        gem = resolve_gem(bridge, entry["gem"])["gem_id"] if entry["gem"] else ""
    row: List[Any] = [int(entry["group"]), int(entry["slot"]), gem]
    if level is not None or quality is not None:
        row.append(int(level) if level is not None else False)
    if quality is not None:
        row.append(int(quality))
    return row


def _lua_trial(bridge: common.Bridge, index: int, trial: Dict[str, Any]) -> Dict[str, Any]:
    """One evaluate_many trial in the shape the bridge's what-if calculator takes."""
    if not isinstance(trial, dict):
        raise ValueError(f"trial {index} must be an object")
    unknown = sorted(set(trial) - _TRIAL_KEYS)
    if unknown:
        raise ValueError(f"trial {index} has unknown key(s) {', '.join(unknown)}; use {', '.join(sorted(_TRIAL_KEYS))}")
    out: Dict[str, Any] = {}
    if trial.get("allocate"):
        out["add"] = [int(n) for n in trial["allocate"]]
        if trial.get("weapon_set"):
            out["alloc_mode"] = changes_tools._weapon_set_number(trial["weapon_set"])
    if trial.get("deallocate"):
        out["remove"] = [int(n) for n in trial["deallocate"]]
    if trial.get("attributes"):
        attributes = {}
        for node, attr in trial["attributes"].items():
            name = changes_tools._ATTRIBUTES.get(str(attr).strip().lower())
            if not name:
                raise ValueError(
                    f"trial {index}: attribute for node {node} must be Strength, Dexterity or Intelligence")
            attributes[str(int(node))] = name
        out["attributes"] = attributes
    if trial.get("new_groups"):
        out["groups"] = [[resolve_gem(bridge, name)["gem_id"] for name in names] for names in trial["new_groups"]]
    if trial.get("gems"):
        out["gems"] = [_gem_change(bridge, index, entry) for entry in trial["gems"]]
    if trial.get("item"):
        item = trial["item"]
        if not isinstance(item, dict) or not item.get("slot") or not item.get("text"):
            raise ValueError(f"trial {index}: item needs slot and text")
        out["item"] = {"slot": str(item["slot"]), "text": common._item_text(item["text"])}
    if trial.get("remove_item") not in (None, ""):
        if "item" in out or trial.get("anoint") not in (None, ""):
            raise ValueError(f"trial {index}: give remove_item, item or anoint, not more than one")
        if not isinstance(trial["remove_item"], str):
            raise ValueError(f"trial {index}: remove_item is a slot name, e.g. \"Helmet\"")
        out["remove_item"] = trial["remove_item"].strip()
    if trial.get("anoint") not in (None, ""):
        if "item" in out:
            raise ValueError(f"trial {index}: give item or anoint, not both")
        anoint = trial["anoint"]
        if not isinstance(anoint, dict):
            anoint = {"node": anoint}
        if anoint.get("node") in (None, ""):
            raise ValueError(f"trial {index}: anoint needs a notable (name or node id)")
        node = anoint["node"]
        out["anoint"] = {"slot": str(anoint.get("slot") or "Amulet"),
                         "node": int(node) if str(node).isdigit() else str(node)}
    if trial.get("mods"):
        mods = trial["mods"]
        if isinstance(mods, str):
            mods = [mods]
        if not isinstance(mods, list) or not all(isinstance(m, str) and m.strip() for m in mods):
            raise ValueError(f"trial {index}: mods is a list of modifier lines, e.g. [\"+20% to Fire Resistance\"]")
        out["mods"] = [m.strip() for m in mods]
    if trial.get("config"):
        out["config"] = dict(trial["config"])  # checked against PoB's list by _evaluate
    if not out:
        raise ValueError(f"trial {index} changes nothing; give allocate, deallocate, gems, new_groups, item, "
                         "remove_item, anoint, mods or config")
    return out


#: most results one call re-checks with PoB's full calculation (each takes about 0.5 s)
MAX_VERIFY = 25

#: a verified stat matches when full and fast differ by at most this fraction (or 0.01)
VERIFY_TOLERANCE = 0.001


def _same(fast: Any, full: Any) -> bool:
    if not isinstance(fast, (int, float)) or not isinstance(full, (int, float)):
        return fast == full
    if math.isinf(fast) or math.isinf(full):
        return fast == full
    return abs(fast - full) <= max(0.01, VERIFY_TOLERANCE * abs(full))


def _verify_note(checked: int, mismatched: int, base_ok: bool) -> str:
    if not checked:
        return "nothing was re-checked"
    if not mismatched and base_ok:
        return (f"PoB's full calculation agrees with the fast one for the {checked} result(s) re-checked")
    parts = []
    if mismatched:
        parts.append(f"{mismatched} of {checked} re-checked result(s) differ")
    if not base_ok:
        parts.append("the build's own numbers differ")
    return ("PoB's full calculation and the fast one disagree: " + "; ".join(parts)
            + ". Trust the full numbers (`verified`)")


def _config_settings(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Configuration options for a measurement only, checked against PoB's list like set_config."""
    if not config:
        return {}
    known = common._request("look_config", vars=list(config), limit=200)
    options = {option["var"]: option for option in known.get("options", [])}
    unknown = [var for var in config if var not in options]
    if unknown:
        raise ValueError(f"PoB has no config option {', '.join(unknown)}; use list_config to find the var")
    return {var: build_tools._config_value(options[var], value) for var, value in config.items()}


def _trial_settings(trials: List[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
    """Each trial's own `config` (by position, from 0), checked like the measurement's."""
    out: Dict[int, Dict[str, Any]] = {}
    for i, trial in enumerate(trials):
        config = trial.get("config") if isinstance(trial, dict) else None
        if not config:
            continue
        if not isinstance(config, dict):
            raise ValueError(f'trial {i + 1}: config is {{"var": value}}, e.g. {{"conditionMoving": true}}')
        out[i] = config
    if not out:
        return out
    known = common._request("look_config", vars=sorted({var for c in out.values() for var in c}), limit=200)
    options = {option["var"]: option for option in known.get("options", [])}
    for i, config in out.items():
        unknown = [var for var in config if var not in options]
        if unknown:
            raise ValueError(f"trial {i + 1}: PoB has no config option {', '.join(unknown)}; use list_config to find "
                             "the var")
        out[i] = {var: build_tools._config_value(options[var], value) for var, value in config.items()}
    return out


def _check_bridge(wi: common.WhatIf, lua_trials: List[Dict[str, Any]]) -> None:
    """Refuse trials an older bridge would silently measure without their config or quality."""
    known = getattr(wi, "trial_keys", None) or []
    asked = {"config": any("config" in t for t in lua_trials),
             "gem_quality": any(len(row) > 4 or row[2] is True for t in lua_trials for row in t.get("gems", []))}
    if any(used and key not in known for key, used in asked.items()):
        raise ValueError("a trial's config and gem quality need a newer bridge than the one Path of Building is "
                         "running: restart Path of Building (pob2-mcp restart) and try again")


def _evaluate(trials: List[Dict[str, Any]], fields: Optional[List[str]], config: Optional[Dict[str, Any]],
              verify: int = 0, score: Any = None, max_trials: int = MAX_TRIALS,
              objective: Optional[Objective] = None, typed_items: bool = False,
              full_dps: bool = False) -> Dict[str, Any]:
    """Run trials with PoB's fast calculator; re-check the `verify` best by `score(index, stats)`
    (None = not a candidate) with PoB's full calculation. Rows keep the trials' order.
    With an active `objective`, each row also gets its `score` and the limits it `breaks`.
    `typed_items`: the item texts come from the caller, not from PoB, so lost labels are put back."""
    if not trials:
        raise ValueError("give at least one trial")
    if len(trials) > max_trials:
        raise ValueError(f"at most {max_trials} trials per call; split the list")
    if verify < 0 or verify > MAX_VERIFY:
        raise ValueError(f"verify is 0 to {MAX_VERIFY} (each re-check takes about 0.5 s)")
    keys = list(fields) if fields else list(common.HEADLINE)
    # PoB's Full DPS takes longer, so trials have it only when something asked for it
    wants_full_dps = full_dps or (objective is not None and objective.full_dps)
    if objective is not None and not objective.active:
        objective = None
    if objective is not None:
        keys = objective.keys(keys)
    settings = _config_settings(config)
    trial_settings = _trial_settings(trials)
    verification: Optional[Dict[str, Any]] = None
    with common.Bridge(timeout=120.0) as bridge:
        xml = bridge.read()
        lua_trials = []
        for i, trial in enumerate(trials, 1):
            try:
                lua_trials.append(_lua_trial(bridge, i, trial))
            except (PoB2Error, KeyError, TypeError) as exc:
                raise ValueError(f"trial {i}: {exc}") from exc
            if i - 1 in trial_settings:
                lua_trials[-1]["config"] = trial_settings[i - 1]
        item_notes = _label_items(bridge, xml, lua_trials) if typed_items else {}
        with common.WhatIf(xml, fields=keys, bridge=bridge, config=settings or None) as wi:
            _check_bridge(wi, lua_trials)
            wi.full_dps = wants_full_dps
            base = dict(wi.base)
            if objective is not None:
                objective.check(base)
            gap = {k: v for k, v in (getattr(wi, "baseline_gap", None) or {}).items() if k in keys}
            results = wi.eval(lua_trials, dedupe=True)
            if verify:
                scored = []
                for i, result in enumerate(results):
                    value = score(i, result.get("out") or {}, base) if result.get("ok") else None
                    if isinstance(value, (int, float)):
                        scored.append((value, i))
                picked = [i for _, i in sorted(scored, key=lambda t: t[0], reverse=True)[:verify]]
                started = datetime.now()
                full_base, checks = wi.check([lua_trials[i] for i in picked])
                verification = {"full_base": full_base, "checks": dict(zip(picked, checks)),
                                "seconds": round((datetime.now() - started).total_seconds(), 1)}
    rows: List[Dict[str, Any]] = []
    for i, (trial, result) in enumerate(zip(trials, results), 1):
        row: Dict[str, Any] = {"index": i}
        if trial.get("name"):
            row["name"] = trial["name"]
        if result.get("ok"):
            stats = result.get("out") or {}
            row.update(ok=True, stats=stats, change={
                k: {"after": v, "change": v - base[k]} for k, v in stats.items()
                if k in base and v != base[k]})
            if "same_as" in result:
                row["same_as"] = result["same_as"]
            if result.get("orphaned"):
                row["orphaned"] = result["orphaned"]
            if i - 1 in item_notes:
                row["item_text"] = item_notes[i - 1]
            _judge(row, stats, base, objective)
        else:
            row.update(ok=False, error=result.get("error", "PoB could not calculate this trial"))
        rows.append(row)
    answer: Dict[str, Any] = {"source": "Path of Building", "base": base, "trials": len(trials), "rows": rows}
    if objective is not None:
        answer["objective"] = objective.summary(base)
    if gap:
        answer["baseline_gap"] = {"note": "PoB's first calculation of the freshly loaded build differed from its "
                                          "second; every figure here uses the second.",
                                  "fields": {k: {"first": a, "second": b} for k, (a, b) in gap.items()}}
    if verification is not None:
        full_base = verification["full_base"]
        base_diff = {k: {"fast": base[k], "full": full_base.get(k)}
                     for k in base if not _same(base[k], full_base.get(k))}
        mismatched = 0
        for i, check in verification["checks"].items():
            row = rows[i]
            if not check.get("ok"):
                row["verified"] = {"ok": False, "error": check.get("error", "PoB could not calculate this change")}
                mismatched += 1
                continue
            full = check.get("out") or {}
            diff = {k: {"fast": v, "full": full.get(k)} for k, v in row["stats"].items() if not _same(v, full.get(k))}
            entry: Dict[str, Any] = {"ok": True, "matches": not diff}
            if diff:
                mismatched += 1
                entry["differences"] = diff
            # the full numbers are shown even when they agree, next to the fast ones
            entry["change"] = {k: {"after": v, "change": v - full_base[k]} for k, v in full.items()
                               if k in full_base and v != full_base[k]}
            if objective is not None and all(k in full_base for k in objective.keys([])):
                _judge(entry, full, full_base, objective)
            row["verified"] = entry
        answer["verification"] = {"checked": len(verification["checks"]), "mismatched": mismatched,
                                  "base_matches": not base_diff, "seconds": verification["seconds"],
                                  "note": _verify_note(len(verification["checks"]), mismatched, not base_diff)}
        if base_diff:
            answer["verification"]["base_differences"] = base_diff
            answer["verification"]["full_base"] = full_base
    return answer


def _judge(entry: Dict[str, Any], stats: Dict[str, Any], base: Dict[str, Any],
           objective: Optional[Objective]) -> None:
    """Score a result and list the limits it breaks (only when goals or limits were given)."""
    if objective is None:
        return
    if objective.weighted:
        entry["score"] = objective.score(stats, base)
    if objective.limits:
        broken = objective.breaks(stats, base)
        entry["meets_limits"] = not broken
        if broken:
            entry["breaks"] = broken
