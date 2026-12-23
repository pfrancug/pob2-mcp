"""Compare the reference builds with the running Path of Building.

    python tests/live/reference.py              compare with the stored numbers
    python tests/live/reference.py bow minion   only these builds
    python tests/live/reference.py --update     store PoB's numbers as the new reference

Path of Building must be running with the pob2-mcp bridge. Each build in ``builds/`` is
calculated as a hidden build: the build on screen and the user's files are not touched.
Every number in ``expected.json`` is PoB's own. Run this after a PoB update to see what
changed, and use ``--update`` once the differences are understood.

The builds are made up for this check and are not anyone's character:

* ``bow``          Deadeye: bow attack, lightning rod, herald
* ``minion``       Infernalist: skeletons, a spectre, the hellhound
* ``support``      Tactician: banners, an aura, a Blasphemy curse, a shield
* ``weapon-set``   Master at Arms: two weapon sets with passives of their own
* ``multi-skill``  Stormweaver: four spells counted in Full DPS

Exit code: 0 all the same, 1 differences, 2 the check could not run.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "src"))

from pob2_mcp import control  # noqa: E402
from pob2_mcp.live import Bridge, LiveError  # noqa: E402
from pob2_mcp.pob_calc import PoBCalc, PoBCalcError, PoBUnavailable, calculate  # noqa: E402

BUILDS = HERE / "builds"
EXPECTED = HERE / "expected.json"

#: relative difference that still counts as the same number (floating-point noise)
TOLERANCE = 1e-6

#: the build's own numbers that are stored; a group's numbers are all stored
FIELDS = (
    "TotalDPS", "CombinedDPS", "FullDPS", "FullDotDPS", "AverageHit", "AverageDamage", "Speed",
    "HitChance", "CritChance", "CritMultiplier", "TotalEHP", "Life", "LifeUnreserved", "EnergyShield",
    "Mana", "ManaUnreserved", "Spirit", "SpiritUnreserved", "Armour", "Evasion", "EffectiveBlockChance",
    "FireResist", "ColdResist", "LightningResist", "ChaosResist", "PhysicalMaximumHitTaken",
    "FireMaximumHitTaken", "ColdMaximumHitTaken", "LightningMaximumHitTaken", "ChaosMaximumHitTaken",
    "Str", "Dex", "Int", "LifeRegenRecovery", "ManaRegenRecovery", "EffectiveMovementSpeedMod",
)
MINION_FIELDS = ("TotalDPS", "CombinedDPS", "AverageDamage", "Speed", "CritChance", "Life", "TotalEHP")


def build_hash(path: Path) -> str:
    """Hash of a build file, the same whatever line endings git checked out."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def snapshot(calc: PoBCalc) -> Dict[str, Any]:
    """The part of PoB's answer that is stored and compared."""
    groups: List[Dict[str, Any]] = []
    for group in calc.groups:
        entry: Dict[str, Any] = {"skill": group.skill, "output": dict(sorted(group.output.items()))}
        inactive = {g["name"]: g["inactive_reason"] for g in group.gems if g.get("inactive_reason")}
        if inactive:
            entry["inactive_gems"] = inactive
        if group.minion_output:
            entry["minion"] = {k: group.minion_output[k] for k in MINION_FIELDS if k in group.minion_output}
        if group.error:
            entry["error"] = group.error
        groups.append(entry)
    return {
        "class": calc.class_name, "ascendancy": calc.ascendancy, "level": calc.level,
        "points_used": calc.points_used, "ascendancy_points_used": calc.ascendancy_points_used,
        "output": {k: calc.output[k] for k in FIELDS if k in calc.output},
        "groups": groups,
    }


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def differences(old: Any, new: Any, where: str = "") -> List[str]:
    """One plain line for each stored value that is not the same any more."""
    if isinstance(old, dict) and isinstance(new, dict):
        lines: List[str] = []
        for key in list(old) + [k for k in new if k not in old]:
            lines += differences(old.get(key), new.get(key), f"{where} {key}".strip())
        return lines
    if isinstance(old, list) and isinstance(new, list):
        lines = []
        for i in range(max(len(old), len(new))):
            a, b = (x[i] if i < len(x) else None for x in (old, new))
            name = (a or b or {}).get("skill") or "no skill"
            lines += differences(a, b, f"{where} {i + 1} ({name})")
        return lines
    if _is_number(old) and _is_number(new):
        if abs(new - old) <= TOLERANCE * max(abs(old), abs(new), 1.0):
            return []
        change = f" ({(new / old - 1) * 100:+.2f}%)" if old else ""
        return [f"{where}: {old:.6g} -> {new:.6g}{change}"]
    return [] if old == new else [f"{where}: {_text(old)} -> {_text(new)}"]


def _text(value: Any) -> str:
    if value is None:
        return "nothing"
    return "numbers" if isinstance(value, (dict, list)) else str(value)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Compare the reference builds with the running Path of Building")
    parser.add_argument("builds", nargs="*", help="build names (default: all)")
    parser.add_argument("--update", action="store_true", help="store PoB's numbers as the new reference")
    args = parser.parse_args(argv)

    paths = {p.stem: p for p in sorted(BUILDS.glob("*.xml"))}
    unknown = [name for name in args.builds if name not in paths]
    if unknown:
        print(f"no reference build called {', '.join(unknown)}; there are: {', '.join(paths)}")
        return 2
    if args.update and args.builds:
        print("--update stores all builds at once, so they all come from one PoB version; leave out the names")
        return 2
    names = args.builds or list(paths)
    stored = json.loads(EXPECTED.read_text(encoding="utf-8")) if EXPECTED.exists() else {}
    known = stored.get("builds") or {}
    version = control.installed_version()["version"]
    print(f"Path of Building {version}; stored numbers are from {stored.get('pob_version') or 'nowhere yet'}")

    results: Dict[str, Any] = {}
    failed = different = 0
    try:
        with Bridge(timeout=60.0) as bridge:
            for name in names:
                try:
                    calc = calculate(paths[name].read_text(encoding="utf-8"), bridge=bridge)
                except PoBCalcError as exc:
                    failed += 1
                    print(f"{name}: PoB could not calculate it: {exc}")
                    continue
                results[name] = {"file_sha256": build_hash(paths[name]), **snapshot(calc)}
                if args.update:
                    continue
                if name not in known:
                    failed += 1
                    print(f"{name}: no stored numbers; run with --update")
                    continue
                if known[name]["file_sha256"] != results[name]["file_sha256"]:
                    failed += 1
                    print(f"{name}: the build file changed since its numbers were stored; run with --update")
                    continue
                lines = differences(known[name], results[name])
                different += bool(lines)
                print(f"{name}: " + (f"{len(lines)} difference(s)" if lines else "same"))
                for line in lines:
                    print(f"  {line}")
    except (LiveError, PoBUnavailable) as exc:
        print(f"Path of Building could not be reached: {exc}")
        return 2

    if failed:
        if args.update:
            print("nothing was stored")
        return 2
    if args.update:
        EXPECTED.write_text(json.dumps({"pob_version": version, "builds": results}, indent=1) + "\n",
                            encoding="utf-8", newline="\n")
        print(f"stored {len(results)} build(s) from Path of Building {version}")
        return 0
    return 1 if different else 0


if __name__ == "__main__":
    raise SystemExit(main())
