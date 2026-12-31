"""What every tool group shares: the MCP server object, the bridge request and calculation
helpers, and the wrapper that turns an exception into a plain error answer."""

from __future__ import annotations

import difflib
import math
from typing import Any, Dict, List, Optional, Tuple

from mcp.server.mcpserver import MCPServer

from .. import background, banners, control, diagnostics, item_labels, legality, prompts
from ..exceptions import PoB2Error
from ..live import Bridge as LiveBridge
from ..live import BridgeCommandError, LiveError, LiveVerifyError, NoBuildOpenError, expecting
from ..pob_calc import PoBCalcError, PoBUnavailable, calculate
from ..pob_whatif import WhatIf  # noqa: F401 - the tool modules use common.WhatIf

INSTRUCTIONS = """Drive Path of Building (PoE2). All numbers come from Path of Building; never
estimate one. If PoB is not reachable, call pob_status, then pob_inject / pob_start as it
advises. Edits go to the build open in PoB, unsaved until save_build: pass expected_build (name
or path) when you know which it must be. With build (a saved build's path) they change that file
at once, with a backup. Deleting builds or folders needs confirm=true: ask the user first.
Rankings, comparisons and checks run in a hidden PoB; pass a saved build's path as build
instead of opening it. Use open_build only to show a build.
""" + prompts.TOOL_GUIDE

mcp = MCPServer(name="pob2-mcp", instructions=INSTRUCTIONS)
prompts.register(mcp)

#: the stats rankings, scenarios and trials report unless asked for others (keys of PoB's
#: output); get_stats and the before/after of an edit show SIDEBAR as well
HEADLINE = [
    "TotalDPS", "CombinedDPS", "FullDPS", "AverageHit", "AverageDamage", "Speed", "CritChance",
    "Life", "EnergyShield", "Mana", "Spirit", "TotalEHP", "Armour", "Evasion",
    "FireResist", "ColdResist", "LightningResist", "ChaosResist",
    "BlockChance", "MovementSpeedMod", "Str", "Dex", "Int",
]

#: the rest of what PoB's sidebar shows (Modules/BuildDisplayStats.lua). Like there, a stat
#: that is 0 is left out
SIDEBAR = [
    "MainHand.AverageHit", "OffHand.AverageHit", "MainHand.Accuracy", "OffHand.Accuracy",
    "HitChance", "PreEffectiveCritChance", "CritMultiplier",
    "TotalDot", "BleedDPS", "IgniteDPS", "PoisonDPS", "BurningGroundDPS", "CausticGroundDPS", "DecayDPS",
    "TotalDotDPS", "ImpaleDPS", "CullingDPS", "ReservationDPS", "FullDotDPS",
    "MinionDPS", "Minion.AverageDamage", "Minion.Speed", "Minion.TotalDPS", "Minion.Life", "ActiveMinionLimit",
    "Cooldown", "AreaOfEffectRadiusMetres", "ManaCost", "ManaPerSecondCost", "LifeCost", "LifePerSecondCost",
    "ESCost", "ESPerSecondCost",
    "PhysicalMaximumHitTaken", "FireMaximumHitTaken", "ColdMaximumHitTaken", "LightningMaximumHitTaken",
    "ChaosMaximumHitTaken",
    "SpiritUnreserved", "LifeUnreserved", "ManaUnreserved",
    "LifeRegenRecovery", "LifeLeechGainRate", "ManaRegenRecovery", "ManaLeechGainRate",
    "EnergyShieldRegenRecovery", "EnergyShieldLeechGainRate", "Ward", "WardRegenRecovery", "TotalNetRegen",
    "EvadeChance", "DeflectChance", "PhysicalDamageReduction", "EffectiveBlockChance", "EffectiveSpellBlockChance",
    "FireResistOverCap", "ColdResistOverCap", "LightningResistOverCap", "ChaosResistOverCap",
    "EffectiveMovementSpeedMod", "ReqStr", "ReqDex", "ReqInt",
]

SKILL_HEADLINE = ["TotalDPS", "CombinedDPS", "AverageHit", "AverageDamage", "MainHand.AverageHit",
                  "OffHand.AverageHit", "Speed", "CritChance", "CritMultiplier", "HitChance",
                  "ManaCost", "LifeCost", "Cooldown", "ActiveMineLimit"]

#: the minion of a skill (one of them), from PoB's minion sidebar
MINION_HEADLINE = ["CombinedDPS", "TotalDPS", "TotalDotDPS", "AverageDamage", "Speed", "CritChance",
                   "Cooldown", "Life", "EnergyShield"]
#: shown for a minion only when it has them
MINION_AILMENTS = ["PoisonDPS", "BleedDPS", "IgniteDPS"]


def _clean(value: Any) -> Any:
    """JSON-safe: non-finite numbers become None (PoB uses inf for 'no limit')."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def Bridge(*args: Any, **kwargs: Any) -> LiveBridge:  # noqa: N802 - used like the class it stands for
    """The bridge a tool's body uses: to the hidden PoB inside ``background.hidden`` (a body run
    with ``_safe(..., build=...)``), else to PoB on screen. ``LiveBridge`` always reaches the
    one on screen."""
    return background.current(kwargs.get("timeout")) or LiveBridge(*args, **kwargs)


def live_request(command: str, timeout: float = 20.0, **params: Any) -> Dict[str, Any]:
    """``_request`` that always reaches PoB on screen."""
    with LiveBridge(timeout=timeout) as bridge:
        reply = bridge.request(command, timeout=timeout, **params)
    return {k: v for k, v in reply.items() if k not in ("id", "ok")}


def _request(command: str, timeout: float = 20.0, **params: Any) -> Dict[str, Any]:
    with Bridge(timeout=timeout) as bridge:
        reply = bridge.request(command, timeout=timeout, **params)
    return {k: v for k, v in reply.items() if k not in ("id", "ok")}


def _pick(output: Dict[str, float], fields: Optional[List[str]]) -> Dict[str, Any]:
    """The asked stats; "MainHand.*" takes every stat with that prefix, "*" all of them."""
    if not fields:
        picked = {key: output[key] for key in HEADLINE if key in output}
        picked.update({key: output[key] for key in SIDEBAR if output.get(key)})
        return picked
    picked = {}
    for key in fields:
        if key.endswith("*"):
            picked.update({k: v for k, v in output.items() if k.startswith(key[:-1])})
        elif key in output:
            picked[key] = output[key]
    return picked


def _unknown_stats(output: Dict[str, float], fields: Optional[List[str]]) -> Dict[str, Any]:
    """Asked stats PoB's output does not have, with the names that look alike: a stat that is
    missing is either misspelt or one PoB has no value for in this build, which is not 0."""
    missing = [key for key in fields or [] if not (key in output or key.endswith("*")
                                                   and any(k.startswith(key[:-1]) for k in output))]
    if not missing:
        return {}
    lower = {k.lower(): k for k in output}
    out = {}
    for key in missing:
        want = key.lower().rstrip("*")
        near = [lower[k] for k in difflib.get_close_matches(want, lower, n=4, cutoff=0.6)]
        near += [name for k, name in lower.items() if want in k and name not in near][:4]
        out[key] = {"similar": near} if near else {}
    return {"not_in_pobs_output": {"stats": out, "note": "PoB gives no value for these names in this build: "
                                                         "misspelt, or nothing in the build has that stat"}}


#: why PoB counts nothing for a gem (bridge.lua groupGems)
IDLE_REASONS = {
    "unsupported": "PoB does not know this gem",
    "superseded": "PoB counts another support of the same kind instead",
    "cannot_apply": "it does not apply to any skill of the group",
}


def _gem_facts(group: Any) -> Dict[str, Any]:
    """Supports of a group that do nothing, and gems PoB calculates at another level than
    the gem's own (levels from items, passives and other supports)."""
    out: Dict[str, Any] = {}
    gems = getattr(group, "gems", None) or []
    idle = [{"gem": g.get("name"), "why": IDLE_REASONS[g["inactive_reason"]]} for g in gems
            if g.get("inactive_reason") in IDLE_REASONS]
    if idle:
        out["does_nothing"] = idle
    levels = {g.get("name"): {"gem": g.get("level"), "with_bonuses": g["effective_level"]} for g in gems
              if g.get("effective_level") is not None}
    if levels:
        out["gem_levels"] = levels
    return out


def _skills(result: Any, fields: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Per skill group: PoB's own numbers for that group's main skill (damage, speed, ...),
    and those of its minion when the skill has one."""
    out: List[Dict[str, Any]] = []
    for group in result.groups:
        entry: Dict[str, Any] = {"group": group.index, "label": group.label, "skill": group.skill,
                                 "enabled": group.enabled, "main": group.index == result.main_group}
        if group.error:
            entry["error"] = group.error
        else:
            entry["stats"] = _pick(group.output, fields or SKILL_HEADLINE)
            entry.update(_gem_facts(group))
            if not entry["stats"].get("ActiveMineLimit"):
                entry["stats"].pop("ActiveMineLimit", None)
            if getattr(group, "notes", None):
                entry["pob_notes"] = group.notes
            if group.disabled_reason:
                entry["disabled_reason"] = group.disabled_reason
            minion = getattr(group, "minion_output", None)
            if minion:
                shown = {k: minion[k] for k in MINION_HEADLINE if k in minion}
                shown.update({k: minion[k] for k in MINION_AILMENTS if minion.get(k)})
                for key in fields or []:  # "Minion.Armour" or "Minion.*" asks for more, of every minion
                    if key.startswith("Minion."):
                        name = key[len("Minion."):]
                        shown.update({k: v for k, v in minion.items()
                                      if k == name or name.endswith("*") and k.startswith(name[:-1])})
                entry["minion"] = {"name": getattr(group, "minion", None), "stats": shown}
        out.append(entry)
    return out


#: what a stat that is not a plain amount is measured in
UNITS = {"CritMultiplier": "times a normal hit (2 is 200% damage)",
         "MovementSpeedMod": "times base movement speed (1.2 is 20% faster)",
         "EffectiveMovementSpeedMod": "times base movement speed (1.2 is 20% faster)"}


def _calc(xml: str, fields: Optional[List[str]] = None, skills: bool = False) -> Dict[str, Any]:
    wanted = [f for f in fields or [] if not f.endswith("*")] if skills else []
    result = calculate(xml, groups=skills, **({"fields": wanted} if wanted else {}))
    answer = {"stats": _pick(result.output, fields), "level": result.level, "class": result.class_name,
              "ascendancy": result.ascendancy, "main_skill_group": result.main_group}
    answer.update(_unknown_stats(result.output, fields))
    units = {key: UNITS[key] for key in UNITS if key in answer["stats"]}
    if units:
        answer["units"] = units
    if skills:
        answer["skills"] = _skills(result, fields)
        if getattr(result, "spirit", None):
            answer["spirit_reserved_by"] = result.spirit
        if getattr(result, "full_dps_skills", None):
            answer["full_dps_parts"] = result.full_dps_skills
        answer.update(diagnostics.notes(xml, result))
    return answer


def _banners_in_game(xml: str, stats: Dict[str, Any], fields: Optional[List[str]] = None) -> Dict[str, Any]:
    """`banners_in_game`: the stats that change when PoB calculates the build with its banners as
    strong as in game. Empty when there is nothing to correct; never costs the caller PoB's numbers."""
    try:
        with Bridge(timeout=120.0) as bridge:
            copy = banners.in_game_copy(xml, bridge)
            if copy is None:
                return {}
            result = calculate(copy[0], groups=False, bridge=bridge)
        changed = banners.differences(stats, _pick(result.output, fields))
        return {"banners_in_game": {"why": banners.WHY, "strength": copy[1], "stats": changed}}
    except Exception as exc:  # noqa: BLE001 - a second calculation must not cost the first one
        return {"banners_in_game": {"error": f"the numbers above are PoB's own; PoB could not calculate them with the "
                                             f"banners as in game ({exc})"}}


def _open_xml(expected_build: str = "") -> str:
    """The open build's XML; with `expected_build`, refused unless that build is open."""
    with Bridge() as bridge:
        return bridge.read(expect=expected_build) if expected_build else bridge.read()


def _expect(expected_build: str) -> Dict[str, str]:
    """The bridge parameter that makes PoB refuse a command unless `expected_build` is open."""
    return {"expect": expected_build} if expected_build else {}


def _library_file(path: str) -> str:
    """XML of a saved build, by its path inside PoB's build folder (read-only)."""
    root = _request("lib_list", recursive=False)["root"]
    return background.saved_file(root, path).read_text(encoding="utf-8")


def _item_text(text: str) -> str:
    """Item text as PoB shows it: one stripped line per row (the XML indents them)."""
    return "\n".join(line.strip() for line in str(text).strip().splitlines())


def _after(finish: Any) -> Dict[str, Any]:
    """The part of an edit's answer read after the change was made. When PoB cannot give it,
    the change still stands, so the answer says so instead of looking like a failed edit."""
    try:
        return finish()
    except Exception as exc:  # noqa: BLE001 - the edit is done and has its undo step
        return {"stats_error": f"the change was made, but PoB could not give its numbers afterwards ({exc}); "
                               "call get_stats"}


def _unread_lines(text: str) -> Dict[str, Any]:
    """`not_read_by_pob` for one item text; empty when PoB reads every line."""
    with Bridge() as bridge:
        return item_labels.unread(bridge, [text])[0]


def _checked(xml: str, fields: Optional[List[str]] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """PoB's stats for a build, and what _new_problems needs to compare it with another one."""
    result = calculate(xml, groups=False, flags=True)
    missing = {kind: result.output.get(f"Missing{kind}Resist") for kind in ("Fire", "Cold", "Lightning", "Chaos")}
    return _pick(result.output, fields), {"flags": result.flags, "missing": missing, "output": result.output}


def _new_problems(before: Dict[str, Any], after: Dict[str, Any], tried: bool = False) -> List[str]:
    """What a change broke, from PoB's answers before and after it (see _checked). `tried`: the
    build itself was not changed, so its skill groups keep the numbers they have now."""
    out = legality.new_problems(before["flags"], after["flags"], IDLE_REASONS, tried)
    for kind, missing in after["missing"].items():
        if missing and before["missing"][kind] == 0:
            out.append(f"{kind} resistance falls below its cap: {after['output'].get(kind + 'Resist'):g}%, "
                       f"{missing:g}% short")
    return out


def _delta(before: Dict[str, Any], after: Dict[str, Any], fields: Optional[List[str]] = None,
           keep: str = "") -> Dict[str, Any]:
    """Before and after per stat. Without `fields` the SIDEBAR stats show only when they
    changed (`keep` names one to show anyway)."""
    out = {}
    for key in sorted(set(before) | set(after)):
        a, b = before.get(key), after.get(key)
        if not fields and a == b and key in SIDEBAR and key != keep:
            continue
        row: Dict[str, Any] = {"before": a, "after": b}
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            row["change"] = b - a if a != b else 0  # two infinite values are equal
            if a and math.isfinite(a) and math.isfinite(b):
                row["change_percent"] = round((b - a) / abs(a) * 100, 2)
        out[key] = row
    return out


def _safe(fn, *args: Any, expected_build: str = "", build: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    """Run a tool's body. With `expected_build`, every read of the open build in it is refused
    unless that build (name or path) is the open one. With `build` ("" or "open": a copy of the
    open build; else a path in PoB's build folder) the body works in the hidden PoB (see
    background.py), where that build is the open one, and the answer names it; None leaves the
    body where it is: on the outer tool's build, else in PoB on screen."""
    try:
        if build is not None:
            return _clean(background.run(lambda: fn(*args, **kwargs), build, expected_build))
        with expecting(expected_build):
            return _clean(fn(*args, **kwargs))
    except BridgeCommandError as exc:
        return {"error": f"Path of Building refused: {exc}"}
    except NoBuildOpenError as exc:
        return {"error": str(exc)}
    except LiveVerifyError as exc:  # PoB answered, but did not keep what was changed
        return {"error": str(exc)}
    except (PoBUnavailable, LiveError) as exc:
        return {"error": f"Path of Building is not reachable: {exc}",
                "hint": "call pob_status; PoB may be closed, the hooks missing, or the bridge switched off"}
    except (PoBCalcError, PoB2Error, ValueError, KeyError, FileNotFoundError, RuntimeError) as exc:
        return {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - a tool answers, it does not crash the server
        return {"error": f"{type(exc).__name__}: {exc}"}


def _guard() -> None:
    """Refuse changes when PoB and our hooks or bridge are out of step (version guard)."""
    repaired = control.auto_reinject()
    if repaired:
        raise RuntimeError(repaired["message"] + "; nothing was changed")
    info = control.version(check_latest=False)
    applied, installed = info.get("hooks_applied_to"), info.get("installed")
    if applied and installed and applied != installed:
        raise RuntimeError(f"Path of Building was updated ({applied} -> {installed}) since the hooks were set "
                           "up; call pob_inject, then pob_restart. Nothing was changed")
    on_disk = control.bridge_file_version()
    if on_disk and control.port_open():
        ping = _request if background.current() is None else live_request  # edits are about PoB on screen
        running = ping("ping", timeout=5).get("bridge")
        if running and running != on_disk:
            raise RuntimeError(f"PoB runs an older bridge ({running}, installed {on_disk}); call pob_restart "
                               "first. Nothing was changed")


def _look(command: str, **params: Any) -> Dict[str, Any]:
    return _safe(_request, command, **{k: v for k, v in params.items() if v is not None})
