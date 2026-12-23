"""What every tool group shares: the MCP server object, the bridge request and calculation
helpers, and the wrapper that turns an exception into a plain error answer."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Optional

from mcp.server.mcpserver import MCPServer

from .. import control, prompts
from ..exceptions import PoB2Error
from ..live import Bridge, BridgeCommandError, LiveError
from ..pob_calc import PoBCalcError, PoBUnavailable, calculate
from ..pob_whatif import WhatIf  # noqa: F401 - the tool modules use common.WhatIf

INSTRUCTIONS = """Drive Path of Building (PoE2), the build planner for Path of Exile 2.
All numbers come from Path of Building itself; never estimate one. If a tool says
PoB is not reachable, call pob_status, then pob_inject / pob_start as it advises.
Edits go to the build open in PoB at that moment. When you know which build that must
be, pass its name or path as expected_build: the tool refuses if another one is open.
Edits change the build open in PoB but are not written to disk until save_build
or save_build_as. Deleting builds or folders needs confirm=true: ask the user first.
A good order for changing a build: inspect (get_build, get_stats, build_warnings,
audit_config), compare on a hidden copy (compare_options, evaluate_many, rank_*,
solve_for, fix_gaps, optimize_tree, optimize_build), apply the winner (edit_build),
verify (get_stats again), undo_edit if it got worse."""

mcp = MCPServer(name="pob2-mcp", instructions=INSTRUCTIONS)
prompts.register(mcp)

#: the stats get_stats returns unless asked for others (keys of PoB's mainOutput)
HEADLINE = [
    "TotalDPS", "CombinedDPS", "FullDPS", "AverageHit", "Speed", "CritChance",
    "Life", "EnergyShield", "Mana", "Spirit", "TotalEHP", "Armour", "Evasion",
    "FireResist", "ColdResist", "LightningResist", "ChaosResist",
    "BlockChance", "MovementSpeedMod", "Str", "Dex", "Int",
]

SKILL_HEADLINE = ["TotalDPS", "CombinedDPS", "AverageHit", "Speed", "CritChance", "HitChance",
                  "ManaCost", "LifeCost", "Cooldown"]


def _clean(value: Any) -> Any:
    """JSON-safe: non-finite numbers become None (PoB uses inf for 'no limit')."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def _request(command: str, timeout: float = 20.0, **params: Any) -> Dict[str, Any]:
    with Bridge(timeout=timeout) as bridge:
        reply = bridge.request(command, timeout=timeout, **params)
    return {k: v for k, v in reply.items() if k not in ("id", "ok")}


def _pick(output: Dict[str, float], fields: Optional[List[str]]) -> Dict[str, Any]:
    if fields == ["*"]:
        return _clean(dict(output))
    keys = fields or HEADLINE
    return _clean({key: output[key] for key in keys if key in output})


def _skills(result: Any, fields: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Per skill group: PoB's own numbers for that group's main skill (damage, speed, ...)."""
    keys = fields if fields and fields != ["*"] else SKILL_HEADLINE
    out: List[Dict[str, Any]] = []
    for group in result.groups:
        entry: Dict[str, Any] = {"group": group.index, "label": group.label, "skill": group.skill,
                                 "enabled": group.enabled, "main": group.index == result.main_group}
        if group.error:
            entry["error"] = group.error
        else:
            entry["stats"] = _pick(group.output, ["*"] if fields == ["*"] else keys)
        out.append(entry)
    return out


def _calc(xml: str, fields: Optional[List[str]] = None, skills: bool = False) -> Dict[str, Any]:
    result = calculate(xml, groups=skills)
    answer = {"stats": _pick(result.output, fields), "level": result.level, "class": result.class_name,
              "ascendancy": result.ascendancy, "main_skill_group": result.main_group}
    if skills:
        answer["skills"] = _skills(result, fields)
    return answer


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
    rel = path.replace("\\", "/").lstrip("/")
    if ".." in rel:
        raise ValueError("path must stay inside PoB's build folder")
    if not rel.lower().endswith(".xml"):
        rel += ".xml"
    return (Path(root) / rel).read_text(encoding="utf-8")


def _item_text(text: str) -> str:
    """Item text as PoB shows it: one stripped line per row (the XML indents them)."""
    return "\n".join(line.strip() for line in str(text).strip().splitlines())


def _delta(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for key in sorted(set(before) | set(after)):
        a, b = before.get(key), after.get(key)
        row: Dict[str, Any] = {"before": a, "after": b}
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            row["change"] = b - a
            if a:
                row["change_percent"] = round((b - a) / abs(a) * 100, 2)
        out[key] = row
    return out


def _safe(fn, *args: Any, **kwargs: Any) -> Dict[str, Any]:
    try:
        return _clean(fn(*args, **kwargs))
    except BridgeCommandError as exc:
        return {"error": f"Path of Building refused: {exc}"}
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
        running = _request("ping", timeout=5).get("bridge")
        if running and running != on_disk:
            raise RuntimeError(f"PoB runs an older bridge ({running}, installed {on_disk}); call pob_restart "
                               "first. Nothing was changed")


def _look(command: str, **params: Any) -> Dict[str, Any]:
    return _safe(_request, command, **{k: v for k, v in params.items() if v is not None})
