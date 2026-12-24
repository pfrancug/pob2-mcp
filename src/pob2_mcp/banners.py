"""Banners as they work in game, beside what PoB shows.

PoB differs from the game in two ways (read on a character sheet, December 2026; the
resistances matched exactly with none and with all three banners planted):

* it multiplies "Banner Skills have increased Aura Magnitudes" with "Aura Skills have increased
  Magnitudes"; the game adds them;
* without "Is Banner Planted?" it counts no banner, although those in Enduring Legacy are
  always on.

PoB 0.27 also gave the banners in Enduring Legacy full strength; 0.28 weakens them as the game
does. `banner_facts` says as `legacy_more` what PoB still leaves out (0 from 0.28 on).

A planted banner replaces the weaker copy in Enduring Legacy, in PoB and in the game. This
module writes a copy of the build that makes up for the differences with ordinary Configuration
options and custom modifiers. PoB calculates that copy, so every number is still PoB's.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Tuple

from . import live_edit, live_gems
from .api import Build
from .diagnostics import BANNERS
from .live import BridgeCommandError

PLANTED = "bannerPlanted"
_VALOUR = "bannerValour"  # only a placed banner has it
WHY = ("PoB and the game differ on banners. `pob` is what PoB shows; `in_game` is PoB's calculation again with the "
       "banner strengths checked in game (December 2026). Tell the user both numbers and that they differ. "
       "The check read resistances; that a banner's other effects follow the same strength is assumed.")


def _strength(copy: Mapping[str, Any]) -> Tuple[float, float]:
    """A banner copy's aura strength as PoB has it and as in game (1 = the gem's own numbers)."""
    aura, magnitude = copy["aura_inc"] / 100, copy["magnitude_inc"] / 100
    more = copy["aura_more"] * copy["magnitude_more"]
    legacy = 1 + (copy.get("legacy_more") or 0) / 100
    return (1 + aura) * (1 + magnitude) * more, (1 + aura + magnitude) * more * legacy


def in_game_copy(xml: str, bridge: Any) -> Optional[Tuple[str, List[Dict[str, Any]]]]:
    """The build with its banners as strong as in game, and each banner's strength; None when
    the build has no banner PoB gets wrong."""
    if not any(name in xml for name in BANNERS):
        return None
    try:
        facts = bridge.request("banner_facts", timeout=60, xml=xml)
    except BridgeCommandError as exc:
        if "unknown cmd" in str(exc):  # an older bridge still runs in PoB
            raise RuntimeError("PoB runs an older bridge without this; call pob_restart") from exc
        raise
    planted = bool(facts.get("planted"))
    rows: List[Dict[str, Any]] = []
    lines: List[str] = []
    unused: Dict[str, str] = {}
    build = Build.loads(xml)
    for name in BANNERS:
        copies = [c for c in facts.get("banners") or [] if c["name"] == name]
        counted = [c for c in copies if planted or c.get("legacy")]
        if not counted:
            if copies and not planted:
                unused[name] = f"Aura Skills have {_points(copies[0], 0)}% reduced {name} Aura Magnitudes"
            continue
        best = max(counted, key=lambda c: _strength(c)[1])
        real = _strength(best)[1]
        shown = max(_strength(c)[0] for c in counted) if planted else 0.0
        if abs(shown - real) <= 0.005 * real:
            continue
        rows.append({"banner": name, "counts": "the one in Enduring Legacy" if best.get("legacy") else "the planted one",
                     "pob_percent": round(shown * 100, 1), "in_game_percent": round(real * 100, 1)})
        # the line weakens every copy of the banner: enough for the strongest one PoB counts
        points = max(_points(c, real) for c in copies)
        if points:
            lines.append(f"Aura Skills have {abs(points)}% {'reduced' if points > 0 else 'increased'} "
                         f"{name} Aura Magnitudes")
    if not rows:
        return None
    if not planted:
        # PoB can only count all banners or none: count all, and leave nothing of those not planted
        lines += unused.values()
        live_edit.set_config(build, PLANTED, True)
        if live_edit.config_inputs(build).get(_VALOUR):
            live_edit.set_config(build, _VALOUR, 0)
        for copy in facts["banners"]:
            if not copy.get("legacy") and copy["name"] not in unused:
                _stand_in(build, copy, next(
                    c for c in facts["banners"] if c["name"] == copy["name"] and c.get("legacy")))
    if lines:
        live_edit.add_custom_mods(build, lines)
    return build.to_xml(), rows


def _points(copy: Mapping[str, Any], real: float) -> int:
    """The "reduced Aura Magnitudes" that brings PoB's strength for this copy to `real`:
    (1 + aura - points) * (1 + magnitude) * more = real."""
    per_point = (1 + copy["magnitude_inc"] / 100) * copy["aura_more"] * copy["magnitude_more"]
    return round((_strength(copy)[0] - real) / per_point * 100) if per_point else 0


def _stand_in(build: Build, copy: Mapping[str, Any], legacy: Mapping[str, Any]) -> None:
    """Give a banner that is not planted the gem level of the one in Enduring Legacy. PoB, told
    that all are planted, may count either copy, and then both say the same. The gem stays on,
    with its quality, because it reserves Spirit also while not planted."""
    groups = {g["index"]: g["gems"] for g in live_gems.read_skill_groups(build)["groups"]}

    def gems(of: Mapping[str, Any]) -> List[Tuple[int, Mapping[str, Any]]]:
        return [(i, gem) for i, gem in enumerate(groups[of["group"]], 1)
                if gem.get("name") == copy["name"] and gem["enabled"]]

    for _, held in gems(legacy)[:1]:
        for index, _ in gems(copy):
            live_gems.set_gem(build, copy["group"], index, level=held["level"])


def differences(pob: Mapping[str, Any], in_game: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    """The stats that are not the same in both.
    A stat that only one of them has is 0 in the other (a sidebar stat of 0 is left out)."""
    return {k: {"pob": pob.get(k, 0), "in_game": in_game.get(k, 0)} for k in [*pob, *(k for k in in_game if k not in pob)]
            if pob.get(k, 0) != in_game.get(k, 0)}
