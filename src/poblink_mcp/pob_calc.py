"""Path of Building as the calculator.

Every number this tool shows should be PoB's own number.  This module asks the
running Path of Building to calculate a build and returns what PoB computed.

How it works: the bridge's ``calc`` command (``lua/bridge.lua``)
creates a *hidden* build object inside PoB from ``Modules/Build`` - the same
module PoB uses for its own build screen - loads the XML into it, reads
``calcsTab.mainOutput`` and the output of every skill group, and throws the
object away.  The build the user has open in PoB is never touched, nothing is
written to disk, and no PoB file is changed.

    from poblink_mcp.pob_calc import calculate
    result = calculate(xml_text)
    result.output["TotalDPS"]          # PoB's number
    result.groups[0].superseded        # supports PoB switched off

When PoB is not running the call raises :class:`PoBUnavailable`; callers must
then report the numbers as *unknown*, never fall back to a guess.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from poblink_mcp.live import Bridge, LiveError

__all__ = ["PoBCalc", "PoBGroup", "PoBUnavailable", "PoBCalcError", "calculate", "calculate_file", "SOURCE_LABEL"]

SOURCE_LABEL = "Path of Building"


class PoBUnavailable(RuntimeError):
    """PoB is not running or the bridge cannot be reached: numbers are unknown."""


class PoBCalcError(RuntimeError):
    """PoB was reached but could not calculate this build (it said why)."""


@dataclass
class PoBGroup:
    index: int
    label: Optional[str]
    enabled: bool
    skill: Optional[str]
    skill_types: List[str]
    skill_flags: List[str]
    gems: List[Dict[str, Any]]
    superseded: List[str]
    output: Dict[str, float]
    minion_output: Optional[Dict[str, float]] = None
    error: Optional[str] = None

    @classmethod
    def from_reply(cls, raw: Dict[str, Any]) -> "PoBGroup":
        return cls(
            index=int(raw.get("index") or 0),
            label=raw.get("label"),
            enabled=bool(raw.get("enabled", True)),
            skill=raw.get("skill"),
            skill_types=list(raw.get("skillTypes") or []),
            skill_flags=list(raw.get("skillFlags") or []),
            gems=list(raw.get("gems") or []),
            superseded=list(raw.get("superseded_supports") or []),
            output={k: float(v) for k, v in (raw.get("output") or {}).items() if isinstance(v, (int, float))},
            minion_output=raw.get("minion_output") or None,
            error=raw.get("error"),
        )

    def as_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index, "label": self.label, "enabled": self.enabled, "skill": self.skill,
            "skill_types": self.skill_types, "skill_flags": self.skill_flags, "gems": self.gems,
            "superseded_supports": self.superseded, "output": self.output,
            "minion_output": self.minion_output, "error": self.error,
        }


@dataclass
class PoBCalc:
    """What PoB calculated for one build."""

    output: Dict[str, float]
    groups: List[PoBGroup] = field(default_factory=list)
    main_group: Optional[int] = None
    level: Optional[int] = None
    class_name: Optional[str] = None
    ascendancy: Optional[str] = None
    tree_version: Optional[str] = None
    points_used: Optional[int] = None
    ascendancy_points_used: Optional[int] = None
    seconds: Optional[float] = None
    source: str = SOURCE_LABEL

    def get(self, key: str) -> Optional[float]:
        return self.output.get(key)

    @property
    def main(self) -> Optional[PoBGroup]:
        for group in self.groups:
            if group.index == self.main_group:
                return group
        return None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source, "output": self.output, "main_group": self.main_group,
            "level": self.level, "class": self.class_name, "ascendancy": self.ascendancy,
            "tree_version": self.tree_version, "points_used": self.points_used,
            "ascendancy_points_used": self.ascendancy_points_used, "seconds": self.seconds,
            "groups": [g.as_dict() for g in self.groups],
        }


def calculate(xml: str, *, groups: bool = True, timeout: float = 60.0,
              bridge: Optional[Bridge] = None) -> PoBCalc:
    """Ask the running PoB to calculate ``xml``. Raises PoBUnavailable / PoBCalcError."""
    if not xml or "<PathOfBuilding" not in xml:
        raise PoBCalcError("this is not a Path of Building build file")
    own = bridge is None
    try:
        if own:
            bridge = Bridge(timeout=timeout).connect()
        reply = bridge.request("calc", timeout=timeout, xml=xml, groups=groups)
    except LiveError as exc:
        name = type(exc).__name__
        if name in {"BridgeCommandError"}:
            raise PoBCalcError(str(exc)) from exc
        raise PoBUnavailable(f"Path of Building could not be reached: {exc}") from exc
    finally:
        if own and bridge is not None:
            try:
                bridge.close()
            except Exception:  # noqa: BLE001
                pass
    output = {k: float(v) for k, v in (reply.get("output") or {}).items() if isinstance(v, (int, float))}
    if not output:
        raise PoBCalcError("Path of Building returned no numbers for this build")
    return PoBCalc(
        output=output,
        groups=[PoBGroup.from_reply(g) for g in (reply.get("groups") or []) if isinstance(g, dict)],
        main_group=reply.get("main_group"),
        level=reply.get("level"),
        class_name=reply.get("class"),
        ascendancy=reply.get("ascendancy"),
        tree_version=reply.get("tree_version"),
        points_used=reply.get("points_used"),
        ascendancy_points_used=reply.get("ascendancy_points_used"),
        seconds=reply.get("seconds"),
    )


def calculate_file(path: str | Path, **kwargs: Any) -> PoBCalc:
    return calculate(Path(path).read_text(encoding="utf-8"), **kwargs)


def main(argv: Optional[List[str]] = None) -> int:  # pragma: no cover - CLI
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Have Path of Building calculate a build file")
    parser.add_argument("build")
    parser.add_argument("--keys", default="TotalDPS,CombinedDPS,Speed,Life,EnergyShield,Mana,TotalEHP,"
                        "FireResist,ColdResist,LightningResist,ChaosResist")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    result = calculate_file(args.build)
    if args.json:
        print(json.dumps(result.as_dict(), indent=2))
        return 0
    print(f"{result.class_name} / {result.ascendancy}, level {result.level}, "
          f"{result.points_used} passive points, calculated by PoB in {result.seconds:.2f}s")
    for key in args.keys.split(","):
        print(f"  {key:18s} {result.get(key)}")
    for g in result.groups:
        extra = f"  switched off by PoB: {', '.join(g.superseded)}" if g.superseded else ""
        print(f"  group {g.index}: {g.label or g.skill} -> DPS {g.output.get('TotalDPS')}{extra}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
