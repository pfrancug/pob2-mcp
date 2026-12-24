"""Party ranking: changes to a support build ranked by what they do for the carry.

Every number is PoB's full calculation. The support build (with a change applied) is
exported as PoB's "Export Support" writes it, that text goes into the Party tab of a hidden
copy of the carry, and PoB calculates the carry.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import background, banners, diagnostics, legality, party
from ..api import Build
from ..exceptions import PoB2Error
from ..live import BridgeCommandError, NoBuildOpenError
from ..objective import Objective
from ..pob_calc import PoBCalcError, numbers
from . import changes as changes_tools, common, evaluate as evaluate_tools, optimise as optimise_tools
from .common import mcp

#: most options one call measures (each takes about a second)
MAX_OPTIONS = 100

#: the support's own numbers shown for a change (its cost)
SUPPORT_FIELDS = ["Life", "EnergyShield", "TotalEHP", "Spirit", "SpiritUnreserved"]

_OPTION_KEYS = {"changes", "leave_out", "support", "curse_limit"}


def _curse_limit(value: Any) -> Any:
    """None (as PoB has it for the carry), "support", or a number of curses."""
    if value is None or value == "":
        return None
    if isinstance(value, str) and value.strip().lower() == "support":
        return "support"
    text = str(value).strip()
    if isinstance(value, bool) or not text.isdigit() or int(text) > 20:
        raise ValueError('curse_limit is a whole number of curses (0 to 20) or "support"')
    return int(text)


def _checked(options: Any) -> Dict[str, Dict[str, Any]]:
    """The options in one shape: {"name": {"changes", "leave_out", "support", "curse_limit"}}."""
    if options is None:
        return {}
    if not isinstance(options, dict):
        raise ValueError('options is {"option name": [changes]} or {"option name": {"changes": [...], ...}}')
    if len(options) > MAX_OPTIONS:
        raise ValueError(f"at most {MAX_OPTIONS} options per call; split them")
    out = {}
    for name, option in options.items():
        if isinstance(option, list):
            option = {"changes": option}
        if not isinstance(option, dict):
            raise ValueError(f"option {name!r} is a list of changes, or an object with {', '.join(sorted(_OPTION_KEYS))}")
        unknown = set(option) - _OPTION_KEYS
        if unknown:
            raise ValueError(f"option {name!r}: unknown {', '.join(sorted(unknown))}; "
                             f"use {', '.join(sorted(_OPTION_KEYS))}")
        left_out = option.get("leave_out") or []
        clean = {"changes": option.get("changes") or [], "support": str(option.get("support") or "").strip(),
                 "leave_out": [left_out] if isinstance(left_out, str) else list(left_out)}
        if "curse_limit" in option:
            clean["curse_limit"] = _curse_limit(option["curse_limit"])
        if not any(clean[k] for k in ("changes", "support", "leave_out")) and "curse_limit" not in clean:
            raise ValueError(f"option {name!r} changes nothing; give changes, leave_out, support or curse_limit")
        out[str(name)] = clean
    return out


class _Pair:
    """The carry's what-if session and the support's exports, through one bridge connection."""

    def __init__(self, bridge: common.Bridge, session: Any, keys: List[str]) -> None:
        self.bridge, self.session, self.keys = bridge, session, keys
        #: the carry's own curse limit, as PoB has it
        self.own_limit = 0
        self._seen: Dict[Any, Dict[str, Any]] = {}

    def export(self, xml: str) -> Dict[str, Any]:
        reply = self.bridge.request("party_export", timeout=60, xml=xml, flags=True,
                                    fields=SUPPORT_FIELDS + ["EnemyCurseLimit"])
        sections = [{"name": s["name"], "text": s.get("text") or ""} for s in reply.get("sections") or []
                    if s.get("name") in party.SECTIONS]
        stats = numbers(reply.get("stats"))
        return {"sections": sections, "flags": reply.get("flags"), "curse_limit": int(stats.get("EnemyCurseLimit") or 0),
                "stats": {k: stats[k] for k in SUPPORT_FIELDS if k in stats}}

    def in_game(self, xml: str) -> Optional[Tuple[Dict[str, Any], List[Dict[str, Any]]]]:
        """The support's export with its banners as strong as in game, and those strengths; None
        when there is nothing to correct."""
        copy = banners.in_game_copy(xml, self.bridge)
        return None if copy is None else (self.export(copy[0]), copy[1])

    def limit(self, wanted: Any, export: Dict[str, Any]) -> Optional[int]:
        return max(self.own_limit, export["curse_limit"]) if wanted == "support" else wanted

    def carry(self, sections: List[Dict[str, str]], limit: Optional[int] = None) -> Dict[str, Any]:
        """PoB's numbers for the carry with this party; the same party is calculated once."""
        key = (limit, tuple((s["name"], s["text"]) for s in sections if s["text"]))
        if key not in self._seen:
            try:
                reply = self.bridge.request("wi_party", timeout=60, session=self.session.id, sections=sections,
                                            fields=self.keys, **({} if limit is None else {"curse_limit": limit}))
            except BridgeCommandError as exc:
                if "unknown cmd" in str(exc):
                    raise RuntimeError("PoB runs an older bridge without party ranking; call pob_restart") from exc
                raise
            stats = {k: v for k, v in numbers(reply.get("stats")).items() if k in self.keys}
            if not stats:
                raise PoBCalcError("PoB returned no numbers for the carry")
            self._seen[key] = {"stats": stats, "curse_limit": reply.get("curse_limit"),
                               "curses": [{"name": c["name"], "from": "support" if c.get("party") else "carry"}
                                          for c in reply.get("curses") or []]}
        return self._seen[key]


def _landed(result: Dict[str, Any]) -> List[Tuple[str, str]]:
    return sorted((c["name"], c["from"]) for c in result["curses"])


def _unused_curses(sections: List[Dict[str, str]], result: Dict[str, Any]) -> List[str]:
    """Curses the support gives that PoB did not put on the enemy."""
    names = {c["name"] for c in result["curses"]}
    return [name for kind, name in party.effects(sections) if kind == "Curse" and name not in names]


def _measured(result: Dict[str, Any], base: Dict[str, Any], objective: Objective) -> Dict[str, Any]:
    """A row's numbers against the carry with the support as it is now."""
    stats, before = result["stats"], base["stats"]
    row: Dict[str, Any] = {}
    value = objective.score(stats, before)
    if value == float("-inf"):
        return {"ok": False, "error": "PoB gives no usable number to rank this by"}
    row["ok"] = True
    if not objective.weighted:
        row["gain"] = value
        if before[objective.metric]:
            row["gain_percent"] = round(value / abs(before[objective.metric]) * 100, 2)
    evaluate_tools._judge(row, stats, before, objective)
    row["change"] = {k: {"after": v, "change": 0 if v == before[k] else v - before[k]}
                     for k, v in stats.items() if k in before and v != before[k]}
    if _landed(result) != _landed(base):
        row["curses"] = result["curses"]
    if result["curse_limit"] != base["curse_limit"]:
        row["curse_limit"] = result["curse_limit"]
    return row


def _all_effects(*exports: List[Dict[str, str]]) -> List[Tuple[str, str]]:
    """The effects in any of these exports, each once."""
    return list(dict.fromkeys(key for sections in exports for key in party.effects(sections)))


def _worth(row: Dict[str, Any]) -> Dict[str, Any]:
    """A row measured without an effect, read as what the effect is worth."""
    out = dict(row)
    for old, new in (("gain", "worth"), ("score", "worth"), ("gain_percent", "worth_percent")):
        if old in out:
            out[new] = -out.pop(old) or 0
    return out


def _in_game_row(result: Dict[str, Any], base: Dict[str, Any], objective: Objective) -> Dict[str, Any]:
    """The part of a row that is worth repeating with the banners as strong as in game."""
    measured = _measured(result, base, objective)
    return {k: measured[k] for k in ("gain", "gain_percent", "score", "meets_limits", "change", "error") if k in measured}


def _order(row: Dict[str, Any]) -> Tuple[bool, bool, bool, float]:
    return (bool(row.get("ok")), not row.get("support_problems"), row.get("meets_limits", True),
            row.get("score", row.get("gain", 0)) if row.get("ok") else 0)


def in_hidden(body: Callable[[], Dict[str, Any]], *saved: str) -> Dict[str, Any]:
    """`body()` in the hidden PoB, for a body that brings every build it calculates as XML and
    changes nothing. It does not matter which build the hidden PoB holds: the first of `saved`
    (paths in PoB's build folder, "" is a copy of the open build) that it can load. In PoB on screen, saying why,
    when the hidden one cannot be used or there is no build to start it with."""
    begun: List[bool] = []

    def run() -> Dict[str, Any]:
        begun.append(True)
        return body()

    why = ""
    for path in ("",) if background.switched_off() else (saved or ("",)):
        try:
            return background.run(run, path)
        except (NoBuildOpenError, background.HiddenPoBError) as exc:
            why = why or str(exc)
        if begun:  # it stopped on the way, which another build to start with does not help
            break
    answer = body()
    answer.setdefault("slower_because", why)
    return answer


def _is_code(ref: str) -> bool:
    """A build code or link, as ``optimise._any_build_xml`` tells it."""
    return ref.lower().startswith(("http://", "https://")) or (len(ref) > 200 and " " not in ref)


def _name(ref: str) -> str:
    """What an answer calls a build that is not the open one: a saved build's path, a link,
    or "a build code"."""
    if _is_code(ref):
        return ref if ref.lower().startswith("http") else "a build code"
    path = ref.replace("\\", "/").lstrip("/")
    return path if path.lower().endswith(".xml") else path + ".xml"


@mcp.tool()
def rank_party(support: str, options: Optional[Dict[str, Any]] = None, carry: str = "open",
               leave_out: bool = False, curse_limit: Any = None, metric: str = "CombinedDPS",
               goals: Optional[Dict[str, float]] = None, limits: Optional[List[Dict[str, Any]]] = None,
               fields: Optional[List[str]] = None, max_seconds: int = 120,
               expected_build: str = "") -> Dict[str, Any]:
    """Rank changes to a support build by what they do for the carry it plays with, and
    show what each single effect the support gives is worth to the carry. No build is
    changed: it all runs in a hidden PoB, and `build` in the answer names the carry.

    support, carry: "open" (a copy of the open build, unsaved changes included), a path in
    PoB's build folder, or a build code or link (carry defaults to the open build). The
    support replaces whatever the carry's Party tab holds, as party_apply does.
    options: {"option name": [changes]} with changes to the support, shapes as edit_build
    (at most 100). An option can also be an object with any of:
      changes      the same list
      leave_out    names of effects the support then does not give, e.g. ["Enfeeble"]
      support      another support build to try instead (path, code or link)
      curse_limit  as below, for this option only
    leave_out: true also measures the carry without each single effect in turn (auras,
    curses, warcries, links, enemy conditions and modifiers, ...), under `effects`.
    curse_limit: how many curses the enemy can have. PoB uses the carry's own limit
    (default), also for the support's curses. A number sets it for the measurement;
    "support" uses the higher of the two builds' limits.
    metric, goals, limits: what counts as better and what must hold for the carry, as in
    rank_passives and evaluate_many. fields: carry stats to report.
    expected_build: the build that must be open when one of the two is "open".

    Each option is PoB's full calculation of both builds, about 1 s; max_seconds stops
    early and lists what is left in `not_measured`.
    Returns `base` (the carry with the support as it is) and `options`, best first: `gain`
    (or `score`), `change` per carry stat, `party_change` (what the support gives
    differently; empty when nothing reaches the carry), `support_change` (the support's own
    life, energy shield, Spirit, ...) and `support_problems` (what PoB flags about the
    changed support; such options come last). `effects` has `worth`: what the carry loses
    without that effect (below 0: the carry is better off without it); effects worth nothing
    are listed in `effects_without_change`. `curses` says which curses PoB put on the enemy;
    read `curse_note` when it is there.
    `banners_in_game` is there when PoB gets the support's banners wrong: PoB calculated the carry
    again with them as strong as in game (`base`, and `in_game` in each row, measured against that
    base). The order of the rows follows PoB's own numbers, and the carry's
    own banners are not corrected. Tell the user both numbers.
    """
    def measure(wanted: Dict[str, Dict[str, Any]], default_limit: Any, objective: Objective, keys: List[str],
                support_xml: str, carry_xml: str, others: Dict[str, Any]) -> Dict[str, Any]:
        started = time.monotonic()
        not_measured: List[str] = []

        def late(name: str) -> bool:
            if time.monotonic() - started < max_seconds:
                return False
            not_measured.append(name)
            return True

        with common.Bridge(timeout=120.0) as bridge:
            with common.WhatIf(carry_xml, fields=keys + ["EnemyCurseLimit"], bridge=bridge) as session:
                pair = _Pair(bridge, session, keys)
                pair.own_limit = int(session.base.get("EnemyCurseLimit") or 0)
                now = pair.export(support_xml)
                sections = now["sections"]
                base_limit = pair.limit(default_limit, now)
                base = pair.carry(sections, base_limit)
                objective.check(base["stats"])
                alone = pair.carry([], base_limit)
                checker = legality.Checker(now["flags"])
                # the same again with the support's banners as strong as in game
                banner_error = ""
                try:
                    fixed = pair.in_game(support_xml)
                except Exception as exc:  # noqa: BLE001 - must not cost the caller PoB's own numbers
                    fixed, banner_error = None, str(exc)
                real_sections = fixed[0]["sections"] if fixed else sections
                real_base = pair.carry(real_sections, base_limit)
                strength = fixed[1] if fixed else []

                rows: List[Dict[str, Any]] = []
                for name, option in wanted.items():
                    if late(name):
                        continue
                    row: Dict[str, Any] = {"option": name}
                    rows.append(row)
                    try:
                        after, real = now, fixed
                        if option["support"] or option["changes"]:
                            xml = support_xml
                            if option["support"]:
                                xml = others[option["support"]]
                                if isinstance(xml, Exception):
                                    raise xml
                                row["support"] = option["support"]
                            if option["changes"]:
                                build = Build.loads(xml)
                                row["applied"] = changes_tools._apply_changes(build, option["changes"], bridge)
                                xml = build.to_xml()
                            after = pair.export(xml)
                            if not banner_error:
                                real = pair.in_game(xml)
                        given = after["sections"]
                        real_given = real[0]["sections"] if real else given
                        if option["leave_out"]:
                            gives = _all_effects(given, real_given)
                            gone = [k for e in option["leave_out"] for k in party.find_effects(gives, e)]
                            given = party.without(given, gone)
                            real_given = party.without(real_given, gone)
                            row["left_out"] = [f"{kind}: {effect}" for kind, effect in gone]
                        limit = pair.limit(option.get("curse_limit", default_limit), after)
                        result = pair.carry(given, limit)
                        row.update(_measured(result, base, objective))
                        if fixed or real:
                            strength = strength or real[1]
                            row["in_game"] = _in_game_row(pair.carry(real_given, limit), real_base, objective)
                        row["party_change"] = party.describe_change(sections, given)
                        unused = _unused_curses(given, result)
                        if unused:
                            row["curses_not_used"] = unused
                        if after is not now:
                            row["support_change"] = {
                                k: {"after": v, "change": v - now["stats"][k]} for k, v in after["stats"].items()
                                if k in now["stats"] and v != now["stats"][k]}
                            # another support build has no "as it was": all its problems count
                            judge = legality.Checker({"warnings": []}) if option["support"] else checker
                            problems = judge.problems(after["flags"])
                            if problems:
                                row["support_problems"] = problems
                    except (PoBCalcError, PoB2Error, BridgeCommandError, ValueError, KeyError, TypeError,
                            FileNotFoundError) as exc:
                        row.update(ok=False, error=f"missing {exc}" if isinstance(exc, KeyError) else str(exc))
                rows.sort(key=_order, reverse=True)

                worth: List[Dict[str, Any]] = []
                nothing: List[str] = []
                for key in _all_effects(sections, real_sections) if leave_out else ():
                    label = f"{key[0]}: {key[1]}"
                    if late(label):
                        continue
                    result = pair.carry(party.without(sections, [key]), base_limit)
                    measured = _measured(result, base, objective)
                    if fixed:
                        measured["in_game"] = _worth(_in_game_row(
                            pair.carry(party.without(real_sections, [key]), base_limit), real_base, objective))
                    if (measured["ok"] and not measured["change"] and "curses" not in measured
                            and not measured.get("in_game", {}).get("change")):
                        nothing.append(label)
                        continue
                    worth.append({"effect": key[1], "kind": key[0], **_worth(measured)})
                worth.sort(key=lambda e: e.get("worth", float("-inf")), reverse=True)

        answer: Dict[str, Any] = {
            "source": "Path of Building",
            "objective": objective.summary(base["stats"]), "base": base["stats"],
            "curse_limit": base["curse_limit"], "curses": base["curses"],
            "without_support": _measured(alone, base, objective).get("change", {}),
        }
        if banner_error:
            answer["banners_in_game"] = {"error": "the numbers are PoB's own; PoB could not calculate them with the "
                                                  f"banners as in game ({banner_error})"}
        elif strength:
            answer["banners_in_game"] = {
                "why": banners.WHY, "strength": strength, "base": real_base["stats"],
                "stats": banners.differences(base["stats"], real_base["stats"]),
                "without_support": _measured(alone, real_base, objective).get("change", {})}
        if wanted:
            answer["options"] = rows
        if leave_out:
            answer["effects"] = worth
            answer["effects_without_change"] = nothing
        unused = _unused_curses(sections, base)
        if unused:
            answer["curses_not_used"] = unused
        if unused or any(r.get("curses_not_used") for r in rows):
            answer["curse_note"] = (
                "PoB does not put every curse the support gives on the enemy (curses_not_used). It allows as many as "
                "the carry's curse limit, the carry's own first, and picks among the support's in no fixed order, so "
                "the pick can differ between rows and calls: compare `curses`. Set curse_limit, or use leave_out to "
                "choose the curse yourself.")
        if not_measured:
            answer["stopped_early"] = f"stopped after {max_seconds} s; raise max_seconds or give fewer options"
            answer["not_measured"] = not_measured
        notes = diagnostics.notes(support_xml, party=True)
        if notes:
            answer["support_notes"] = notes
        return answer

    def run() -> Dict[str, Any]:
        wanted = _checked(options)
        if not wanted and not leave_out:
            raise ValueError("give options (changes to the support to try), leave_out=true, or both")
        support_ref, carry_ref = str(support or "").strip(), str(carry or "").strip()
        if support_ref == carry_ref:
            raise ValueError("support and carry are the same build; give the other one as a path, code or link")
        if expected_build and "open" not in (support_ref, carry_ref):
            raise ValueError('expected_build is for the open build, but neither support nor carry is "open"')
        default_limit = _curse_limit(curse_limit)
        objective = Objective.parse(None if goals else metric, goals, limits)
        keys = objective.keys(list(fields) if fields else common.HEADLINE)
        # read before going to the hidden PoB: "open" and saved paths are about PoB on screen
        support_xml = optimise_tools._any_build_xml(support_ref, expected_build if support_ref == "open" else "")
        carry_xml = optimise_tools._any_build_xml(carry_ref, expected_build if carry_ref == "open" else "")
        others: Dict[str, Any] = {}  # an option's other support build: its XML, or why there is none
        for ref in dict.fromkeys(option["support"] for option in wanted.values() if option["support"]):
            try:
                others[ref] = optimise_tools._any_build_xml(ref)
            except (PoB2Error, BridgeCommandError, ValueError, KeyError, FileNotFoundError) as exc:
                others[ref] = exc
        # what the hidden PoB holds: the open build when one of the two is it, else a saved one
        saved = "" if "open" in (support_ref, carry_ref) else \
            next((ref for ref in (carry_ref, support_ref) if not _is_code(ref)), "")
        answer = in_hidden(lambda: measure(wanted, default_limit, objective, keys, support_xml, carry_xml,
                                           others), saved)
        if carry_ref != "open":  # else it is the open build's name, as the hidden PoB's answer has it
            answer["build"] = _name(carry_ref)
        answer.update(support=support_ref, carry=carry_ref)
        return answer

    return common._safe(run)
