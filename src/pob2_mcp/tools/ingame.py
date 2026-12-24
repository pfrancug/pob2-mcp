"""In-game results: numbers the player read in the game, stored beside PoB's."""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from .. import control, ingame, party
from ..api import Build
from . import changes as changes_tools, common, party as party_tools
from .common import mcp

_OPTION_KEYS = {"in_game", "build", "changes", "support", "note"}


def _pob_version() -> Optional[str]:
    return control.version(check_latest=False).get("installed")


def _pob_number(xml: str, stat: str, skill: str) -> Any:
    """PoB's full calculation of one stat, for the main skill or the group using `skill`."""
    if not skill:
        stats = common._calc(xml, [stat])["stats"]
    else:
        groups = common._calc(xml, [stat], skills=True)["skills"]
        named = [g for g in groups if g.get("enabled") and skill.casefold() in str(g.get("skill") or "").casefold()]
        exact = [g for g in named if str(g["skill"]).casefold() == skill.casefold()]
        found = exact or named
        if not found:
            raise ValueError(f"no enabled skill group uses {skill!r}; the build has: "
                             + ", ".join(sorted({str(g["skill"]) for g in groups if g.get("skill")})))
        if len(found) > 1 and any(g.get("main") for g in found):
            found = [g for g in found if g.get("main")]
        if len(found) > 1:
            raise ValueError(f"several skill groups match {skill!r}: "
                             + ", ".join(f"{g['skill']} (group {g['group']})" for g in found)
                             + "; make the one you mean the main skill and leave skill out")
        if found[0].get("error"):
            raise ValueError(f"PoB could not calculate {found[0]['skill']}: {found[0]['error']}")
        stats = found[0]["stats"]
    if stat not in stats:
        raise ValueError(f"PoB has no stat {stat!r} for this build (stat names are those of get_stats)")
    return common._clean(stats[stat])


def _option_source(bridge: common.Bridge, option: Dict[str, Any], expected_build: str) -> Dict[str, Any]:
    """What an option starts from, read from PoB on screen: the build's XML and name, and the
    support build's XML."""
    ref = str(option.get("build") or "open").strip()
    if ref == "open":
        xml = bridge.read(expect=expected_build) if expected_build else bridge.read()
        name = bridge.open_name
    else:
        xml, name = common._library_file(ref), ref
    support = str(option.get("support") or "").strip()
    return {"xml": xml, "build": name, "changes": option.get("changes") or [], "support": support,
            "support_xml": common._library_file(support) if support else ""}


def _option_build(bridge: common.Bridge, source: Dict[str, Any]) -> Dict[str, Any]:
    """The build an option stands for: its XML and what to call it."""
    xml = source["xml"]
    out: Dict[str, Any] = {"build": source["build"]}
    changes, support = source["changes"], source["support"]
    if changes or support:
        build = Build.loads(xml)
        if changes:
            out["applied"] = changes_tools._apply_changes(build, changes, bridge)
        if support:
            reply = bridge.request("party_export", timeout=60, xml=source["support_xml"])
            party.set_imported(build, [s for s in reply.get("sections") or [] if s.get("name") in party.SECTIONS])
            out["support"] = support
        xml = build.to_xml()
    return {**out, "xml": xml}


def _checked(options: Any) -> Dict[str, Dict[str, Any]]:
    if not isinstance(options, dict) or not options:
        raise ValueError('options needs at least one entry: {"option name": {"in_game": 514000, "changes": [...]}}')
    for name, option in options.items():
        if not str(name).strip() or not isinstance(option, dict):
            raise ValueError('each option needs a name and an object such as {"in_game": 514000}')
        unknown = set(option) - _OPTION_KEYS
        if unknown:
            raise ValueError(f"option {name!r}: unknown {', '.join(sorted(unknown))}; "
                             f"use {', '.join(sorted(_OPTION_KEYS))}")
        if ingame.number(option.get("in_game")) is None:
            raise ValueError(f"option {name!r} needs in_game: the number read in the game, e.g. 514000")
    return options


@mcp.tool()
def record_ingame(test: str, options: Dict[str, Dict[str, Any]], stat: str = "", skill: str = "",
                  note: str = "", less_is_better: Optional[bool] = None,
                  expected_build: str = "") -> Dict[str, Any]:
    """Store numbers the user read in the game beside PoB's for the same choice, and say
    whether PoB and the game pick the same winner. Only record numbers the user gave you.

    test: a name for the choice, e.g. "sceptre rune". Calling again with the same name adds
    options to it; an option of the same name is replaced.
    options: {"option name": {...}}, the first one recorded being what the others are
    compared with. Keys:
      in_game   the number read in the game (required), e.g. 514000
      build     the build it was read on: "open" (default) or a path in PoB's build folder
      changes   what the option changes on that build (shapes as edit_build); leave out
                when the build already is that option
      support   a support build's path in PoB's build folder: its party effects go into the
                Party tab, as party_apply does (for a carry played with that support)
      note      anything worth keeping, e.g. "hideout, banners planted"
    stat: the PoB stat that matches the number (default CombinedDPS). skill: the skill it
    belongs to, when it is not the main skill. less_is_better: true for costs and the like.
    Every option of a test uses the same stat and skill.

    PoB calculates each option in a hidden PoB: no build is changed. Each option's build
    is kept with the result, so ingame_results can calculate it again later. If PoB cannot
    calculate an option, nothing is recorded.
    """
    def run() -> Dict[str, Any]:
        wanted = _checked(options)
        known = ingame.load(test)
        if known:
            ingame.check_same(known, stat, skill, less_is_better)
        use = known or {"stat": stat or "CombinedDPS", "skill": skill, "less_is_better": bool(less_is_better)}
        version = _pob_version()
        with common.Bridge() as bridge:
            sources = {name: _option_source(bridge, option, expected_build) for name, option in wanted.items()}

        def measure() -> Dict[str, Any]:
            measured: Dict[str, Dict[str, Any]] = {}
            with common.Bridge() as bridge:
                for name, option in wanted.items():
                    try:
                        measured[str(name).strip()] = {"in_game": option["in_game"], "note": option.get("note") or "",
                                                       **_option_build(bridge, sources[name])}
                    except KeyError as exc:
                        raise ValueError(f"option {name!r}: a change is missing {exc}") from exc
            for option in measured.values():
                option.update(pob=_pob_number(option["xml"], use["stat"], use["skill"]), pob_version=version)
            return {"options": measured}

        refs = [str(option.get("build") or "open").strip() for option in wanted.values()]
        calculated = party_tools.in_hidden(measure, "" if "open" in refs else refs[0])
        measured = calculated["options"]
        stored = ingame.store(test, stat=use["stat"], skill=use["skill"], less_is_better=use["less_is_better"],
                              options=measured, note=note)
        out = {"source": "in-game numbers from the player, the rest from Path of Building",
               **ingame.compare(stored["record"])}
        if stored["replaced"]:
            out["replaced"] = stored["replaced"]
        if calculated.get("slower_because"):
            out["slower_because"] = calculated["slower_because"]
        return out
    return common._safe(run)


@mcp.tool()
def ingame_results(test: str = "", only_disagreements: bool = False, recalculate: bool = False,
                   tolerance_percent: float = 1.0) -> Dict[str, Any]:
    """The stored in-game numbers beside PoB's, and where PoB and the game disagree on the
    winner. Look here before recommending a change the user may already have tried.

    test: one test by name (default: all, the latest first).
    only_disagreements: only tests where PoB picks another winner than the game, or sees no
    difference where the game has one.
    recalculate: PoB calculates every shown option again from the build kept with it, e.g.
    after a PoB update; the new numbers replace the stored ones, and `pob_before` shows the
    old number where it moved.
    tolerance_percent: options this close to the best count as equal (default 1).

    Per test: each option's `in_game` and `pob` number with the percent change from the
    first option, `best_in_game`, `best_in_pob`, a `verdict` (agree, disagree,
    pob_sees_no_difference, no_difference_in_game, not_enough) and a `summary`. The two
    numbers need not match in size, since PoB counts the enemy and the game's tooltip does
    not; compare the percent changes.
    """
    def run() -> Dict[str, Any]:
        if ingame.number(tolerance_percent) is None or tolerance_percent < 0:
            raise ValueError("tolerance_percent must be 0 or more")
        if test:
            record = ingame.load(test)
            if record is None:
                names = [r["test"] for r in ingame.load_all()]
                raise ValueError(f"no in-game results are recorded for {test!r}; recorded: "
                                 + (", ".join(names) or "nothing yet"))
            records = [record]
        else:
            records = ingame.load_all()
        slower = None
        if recalculate and records:
            calculated = party_tools.in_hidden(lambda: {"tests": [_recalculate(r) for r in records]})
            slower = calculated.get("slower_because")
            shown = [_stored(r, *found, tolerance_percent) for r, found in zip(records, calculated["tests"])]
        else:
            shown = [ingame.compare(r, tolerance_percent) for r in records]
        differing = [t for t in shown if t["verdict"] in ("disagree", "pob_sees_no_difference")]
        out = {"source": "in-game numbers from the player, the rest from Path of Building",
               "recorded": len(shown), "disagreements": [t["test"] for t in differing],
               "tests": differing if only_disagreements else shown}
        if slower:
            out["slower_because"] = slower
        return out
    return common._safe(run)


def _recalculate(record: Dict[str, Any]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """PoB calculates each option's kept build again: what to store per option, and the old
    number of each that moved. An option PoB cannot calculate any more keeps its old number,
    with the reason. Nothing is stored here."""
    version = _pob_version()
    fresh: Dict[str, Dict[str, Any]] = {}
    before: Dict[str, Any] = {}
    for name, option in record["options"].items():
        try:
            value = _pob_number(option["xml"], record["stat"], record["skill"])
        except (common.PoBCalcError, ValueError) as exc:
            fresh[name] = {"pob_error": f"not calculated again, the number is the earlier one: {exc}"}
            continue
        fresh[name] = {"pob": value, "pob_version": version, "pob_error": ""}
        if value != option.get("pob"):
            before[name] = option.get("pob")
    return fresh, before


def _stored(record: Dict[str, Any], fresh: Dict[str, Dict[str, Any]], before: Dict[str, Any],
            tolerance: float) -> Dict[str, Any]:
    """The test with the newly calculated numbers stored."""
    out = ingame.compare(ingame.update_pob(record["test"], fresh), tolerance)
    for row in out["options"]:
        if row["option"] in before:
            row["pob_before"] = before[row["option"]]
    return out


@mcp.tool()
def delete_ingame(test: str, option: str = "", confirm: bool = False) -> Dict[str, Any]:
    """Delete a stored in-game test, or one option of it. This cannot be undone, so it needs
    confirm=true: ask the user first. No build is touched.
    """
    def run() -> Dict[str, Any]:
        if not confirm:
            raise ValueError("deleting stored in-game results cannot be undone: ask the user, then call again "
                             "with confirm=true. Nothing was deleted")
        return ingame.delete(test, option)
    return common._safe(run)
