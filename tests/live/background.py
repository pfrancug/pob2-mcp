"""Compare Path of Building on screen with the hidden one: same requests, same answers?

    python tests/live/background.py                      bridge requests, then the reference builds
    python tests/live/background.py bow minion           only these reference builds
    python tests/live/background.py --tools rankings     only these tools (module or tool names, or all)
    python tests/live/background.py --reference worker   a second hidden PoB instead of the one on screen

Three parts:

* ``open``    A snapshot of the build open in PoB is loaded in a worker (``worker_load``). Both are
              asked the same read-only requests: facts, game data, sets, calculations, a what-if
              session, the Power Report.
* ``builds``  The made-up builds in ``builds/`` are calculated and tried out by both as hidden
              copies. Nothing has to be open for it.
* ``--tools`` Each tool runs once with ``POB2_MCP_WORKERS=0`` (PoB on screen does the work) and
              once in the hidden PoB, in a process of its own. Both times are printed.

Every number that differs by more than 1e-9 (relative; absolute below 1) is listed. Lists with
the same entries in another order are listed apart, and count as a difference only with
``--strict-order``. ``ALLOWED`` has the few fields that must differ, each with its reason.

The bridge on screen can be another version than the repo's: both are printed first. When a
difference may come from that, ``--reference worker`` compares two workers that run the same
bridge; requests that need a build open on screen are then left out.

It only reads. Every file in PoB's build folder is hashed before and after, and the build open on
screen must still be the same one with the same content and unsaved mark.

Exit code: 0 all the same, 1 differences or something changed, 2 a part could not be checked.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import math
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Tuple

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1] / "src"
sys.path.insert(0, str(SRC))

from pob2_mcp import control, engine  # noqa: E402
from pob2_mcp.api import Build  # noqa: E402
from pob2_mcp.live import Bridge, BridgeCommandError, LiveError, NoBuildOpenError  # noqa: E402

BUILDS = HERE / "builds"
TOLERANCE = 1e-9
#: seconds one request may take
TIMEOUT = 300.0

#: what must or may differ: (request or tool, where in the answer, why[, the difference]), as
#: regular expressions
ALLOWED: List[Tuple[str, ...]] = [
    (r"info|read|worker_load", r"open_id", "each PoB counts the builds it opened by itself"),
    (r"info", r"dirty", "the snapshot has the unsaved changes in it, so the hidden PoB has none of its own"),
    (r"info", r"fileInfo\.mtime", "the bridge puts the current time there"),
    (r"wi_open", r"session", "each PoB numbers its what-if sessions by itself"),
    (r"wi_eval", r"frames", "PoB on screen does the trials between its frames, a worker in one go"),
    (r".*", r"(.*\.)?(searched_)?seconds", "how long it took"),
    (r"tool .*", r"(.*\.)?(slower_because|hidden_copies)", "says which PoB did the work"),
    # Two stats give Earthquake's Aftershock a radius (30 and 18), and PoB keeps the one Lua's `pairs`
    # comes to last (CalcActiveSkill.lua mergeStatSet), which changes from one start of PoB to the next
    (r"wi_groups", r"groups\[11\]\.out\.AreaOfEffectRadiusMetres",
     "PoB picks one of two radii for Earthquake's Aftershock at random each time it starts",
     r"(3\.2 -> 1\.9|1\.9 -> 3\.2)\b.*"),
]


#: PoB has two names for these skill types, and the bridge reports whichever Lua finds first
SAME_SKILL_TYPE = {"Hit": "Damage", "ShieldSkill": "RequiresShield", "Strike": "MeleeSingleTarget",
                   "TriggersOtherSkill": "Triggers", "TriggeredByTrap": "Trapped"}


# -- comparing ---------------------------------------------------------------------------
class Row(NamedTuple):
    kind: str  # "value" or "order"
    where: str
    text: str


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _short(value: Any) -> str:
    if value is None:
        return "nothing"
    text = repr(value) if _is_number(value) else value if isinstance(value, str) else json.dumps(value, default=str)
    text = " / ".join(text.splitlines())
    return text if len(text) <= 110 else text[:107] + "..."


def _xml_tree(text: str) -> Any:
    """Build XML as plain data: PoB writes attributes in no fixed order."""
    def plain(element: ET.Element) -> Dict[str, Any]:
        out: Dict[str, Any] = {"tag": element.tag}
        if element.attrib:
            out["attributes"] = dict(element.attrib)
        if (element.text or "").strip():
            out["text"] = element.text
        if len(element):
            out["children"] = [plain(child) for child in element]
        return out
    try:
        return plain(ET.fromstring(text))
    except ET.ParseError:
        return text


def prepared(value: Any) -> Any:
    """An answer ready to compare: build XML in it as data, and one name per skill type."""
    if isinstance(value, dict):
        return {str(key): sorted({SAME_SKILL_TYPE.get(name, name) for name in entry})
                if key in ("skillTypes", "skill_types") and isinstance(entry, list) else prepared(entry)
                for key, entry in value.items()}
    if isinstance(value, (list, tuple)):
        return [prepared(entry) for entry in value]
    if isinstance(value, str) and "<PathOfBuilding" in value[:200]:
        return _xml_tree(value)
    return value


def _fingerprint(value: Any) -> str:
    """The same for two values that differ only in order (and, mostly, in floating-point noise)."""
    if isinstance(value, dict):
        return "{" + ",".join(f"{k}:{_fingerprint(v)}" for k, v in sorted(value.items()) if v is not None) + "}"
    if isinstance(value, list):
        return "[" + ",".join(sorted(_fingerprint(v) for v in value)) + "]" if value else "{}"
    return f"{value:.7g}" if _is_number(value) else repr(value)


#: what names an entry of a list
_NAMES = ("tag", "group", "index", "id", "node_id", "ref", "session", "category", "slot", "var", "skill", "gem",
          "name", "stat", "label", "option", "weapon_set")


def _identity(value: Any) -> Any:
    if isinstance(value, dict):
        named = {key: value[key] for key in _NAMES if isinstance(value.get(key), (str, int))}
        for key in ("id", "name", "nodeId", "slot", "var", "stat"):  # an XML element
            if isinstance(value.get("attributes"), dict) and key in value["attributes"]:
                named["@" + key] = value["attributes"][key]
        return json.dumps(named, sort_keys=True) if named else None
    return None


def _values(rows: Iterable[Row]) -> List[Row]:
    return [row for row in rows if row.kind == "value"]


def differences(a: Any, b: Any, where: str = "") -> List[Row]:
    """What is not the same in two answers (`a` from the reference, `b` from the hidden PoB)."""
    if _is_number(a) and _is_number(b):
        if a == b or (a != a and b != b):
            return []
        if math.isfinite(a) and math.isfinite(b) and abs(a - b) <= TOLERANCE * max(1.0, abs(a), abs(b)):
            return []
        percent = f" ({(b / a - 1) * 100:+.3g}%)" if a and math.isfinite(a) and math.isfinite(b) else ""
        return [Row("value", where, f"{a!r} -> {b!r}{percent}")]
    if isinstance(a, (dict, list)) and isinstance(b, (dict, list)) and not a and not b:
        return []  # Lua has one kind of empty table
    if isinstance(a, dict) and isinstance(b, dict):
        rows: List[Row] = []
        for key in list(a) + [k for k in b if k not in a]:
            rows += differences(a.get(key), b.get(key), f"{where}.{key}" if where else key)
        return rows
    if isinstance(a, list) and isinstance(b, list):
        return _list_differences(a, b, where)
    if isinstance(a, str) and isinstance(b, str) and a != b and "\n" in a and "\n" in b:
        return _list_differences(a.splitlines(), b.splitlines(), f"{where} line")
    return [] if a == b else [Row("value", where, f"{_short(a)} -> {_short(b)}")]


def _list_differences(a: List[Any], b: List[Any], where: str) -> List[Row]:
    straight: Optional[List[Row]] = None
    if len(a) == len(b):
        straight = [row for i, (x, y) in enumerate(zip(a, b)) for row in differences(x, y, f"{where}[{i + 1}]")]
        if not _values(straight):
            return straight
    # the same entries at other places?
    places: Dict[str, List[int]] = {}
    for j, y in enumerate(b):
        places.setdefault(_fingerprint(y), []).append(j)
    left_a, moved, taken = [], 0, set()
    for i, x in enumerate(a):
        match = next((j for j in places.get(_fingerprint(x), []) if j not in taken
                      and not _values(differences(x, b[j]))), None)
        if match is None:
            left_a.append(i)
        else:
            taken.add(match)
            moved += match != i
    left_b = [j for j in range(len(b)) if j not in taken]
    if len(left_a) * len(left_b) <= 10_000:  # rounding can give equal numbers two fingerprints
        for i in list(left_a):
            match = next((j for j in left_b if not _values(differences(a[i], b[j]))), None)
            if match is not None:
                left_a.remove(i)
                left_b.remove(match)
                moved += match != i
    if not left_a and not left_b:
        return [Row("order", where, f"the same {len(a)} entries, {moved} of them at another place")]
    # what is left: entries with the same name are compared, the others are on one side only
    rows: List[Row] = []
    for i in list(left_a):
        name = _identity(a[i])
        match = next((j for j in left_b if name is not None and _identity(b[j]) == name), None)
        if match is not None:
            left_a.remove(i)
            left_b.remove(match)
            rows += differences(a[i], b[match], f"{where}[{i + 1}]")
    rows += [Row("value", f"{where}[{i + 1}]", f"only in the reference: {_short(a[i])}") for i in left_a]
    rows += [Row("value", f"{where}[{j + 1}]", f"only in the hidden PoB: {_short(b[j])}") for j in left_b]
    return straight if straight is not None and len(_values(straight)) <= len(rows) else rows


# -- the report --------------------------------------------------------------------------
class Report:
    def __init__(self, max_lines: int, strict_order: bool, verbose: bool) -> None:
        self.max_lines, self.strict_order, self.verbose = max_lines, strict_order, verbose
        self.same = self.different = self.reordered = 0
        self.allowed: Counter = Counter()
        self.refused: List[str] = []
        self.unchecked: List[str] = []

    def compare(self, what: str, request: str, a: Any, b: Any, extra: str = "") -> bool:
        """Compare two answers and print what differs; True when the values are the same."""
        rows = []
        for row in differences(prepared(a), prepared(b)):
            reason = next((why for name, where, why, *text in ALLOWED
                           if re.fullmatch(name, request) and re.fullmatch(where, row.where)
                           and (not text or re.fullmatch(text[0], row.text))), None)
            if reason:
                self.allowed[reason] += 1
            else:
                rows.append(row)
        values, order = _values(rows), [row for row in rows if row.kind == "order"]
        self.different += bool(values)
        self.reordered += bool(order)
        self.same += not rows
        if rows or extra or self.verbose:
            found = [f"{len(values)} difference(s)"] * bool(values) + [f"{len(order)} other order"] * bool(order)
            print(f"  {what}: {', '.join(found) or 'same'}{extra}")
        for row in values[:self.max_lines]:
            print(f"      {row.where or 'answer'}: {row.text}")
        if len(values) > self.max_lines:
            print(f"      ... and {len(values) - self.max_lines} more")
        for row in order[:self.max_lines]:
            print(f"      order only, {row.where or 'answer'}: {row.text}")
        return not values

    def skip(self, what: str, why: str) -> None:
        self.unchecked.append(f"{what}: {why}")
        print(f"  {what}: not compared, {why}")

    def finish(self) -> int:
        print(f"\n{self.same} same, {self.different} with differences, {self.reordered} with another order, "
              f"{len(self.unchecked)} not compared")
        for reason, count in self.allowed.items():
            print(f"  allowed to differ ({count}x): {reason}")
        if self.refused:
            print(f"  {len(self.refused)} request(s) were refused by both, with the same words:")
            for line in self.refused:
                print(f"    {line}")
        if self.different or (self.strict_order and self.reordered):
            return 1
        return 2 if self.unchecked or not (self.same or self.reordered) else 0


# -- the two sides -----------------------------------------------------------------------
class Refusal(NamedTuple):
    text: str


class Pair:
    """The reference PoB and the hidden one, asked the same."""

    def __init__(self, reference: Bridge, hidden: Bridge, report: Report, on_screen: bool) -> None:
        self.sides = (reference, hidden)
        self.report = report
        self.on_screen = on_screen
        self.seconds = [0.0, 0.0]

    def answers(self, command: str, *params: Dict[str, Any]) -> List[Any]:
        """Both answers; `params` once for both or one for each."""
        out = []
        for i, side in enumerate(self.sides):
            started = time.perf_counter()
            try:
                reply = side.request(command, timeout=TIMEOUT, **params[i if len(params) > 1 else 0])
                out.append({key: value for key, value in reply.items() if key not in ("id", "ok")})
            except (BridgeCommandError, NoBuildOpenError) as exc:
                # without the place in the Lua file, which is another folder and another line
                out.append(Refusal(re.sub(r"[^\s]*\.lua\"?\]?:\d+:\s*", "", str(exc)).strip()))
            self.seconds[i] += time.perf_counter() - started
        return out

    def ask(self, what: str, command: str, *params: Dict[str, Any]) -> List[Any]:
        """Ask both, compare, and return the answers (None for a refusal)."""
        a, b = self.answers(command, *(params or ({},)))
        if isinstance(a, Refusal) and isinstance(b, Refusal) and a == b:
            self.report.refused.append(f"{what}: {_short(a.text)}")
        elif isinstance(a, Refusal) and a.text.lower().find("unknown cmd") >= 0:
            self.report.skip(what, "the bridge on screen is older and does not have this request")
        else:
            shown = [{"refused": x.text} if isinstance(x, Refusal) else x for x in (a, b)]
            self.report.compare(what, command, *shown)
        return [None if isinstance(x, Refusal) else x for x in (a, b)]


def start_worker(options: Optional[str], version: Optional[str]) -> engine.Worker:
    worker = engine.Worker(control.pob_dir(), timeout=TIMEOUT)
    try:
        worker.wait_ready(engine.START_SECONDS)
        if version is not None and worker.eval(engine._VERSION) != version:
            raise LiveError("the installed Path of Building is not the version that is running")
        if options:
            worker.eval(options)
    except BaseException:
        worker.close()
        raise
    return worker


# -- what is asked -----------------------------------------------------------------------
class Case(NamedTuple):
    what: str
    command: str
    params: Dict[str, Any]


def _pages(what: str, command: str, count: int, size: int, **params: Any) -> List[Case]:
    return [Case(f"{what} from {start}", command, {**params, "limit": size, "offset": start})
            for start in range(0, count * size, size)]


def game_data_cases() -> List[Case]:
    """Searches of PoB's game data: no build has to be open."""
    return [
        Case("gems", "look_gems", {"rank": True, "limit": 5000}),
        Case("supports", "look_gems", {"rank": True, "limit": 5000, "support": True}),
        Case("gem Spark", "look_gem", {"name": "Spark", "level": 18, "quality": 20}),
        Case("gem Abiding Hex", "look_gem", {"name": "Abiding Hex"}),
        Case("uniques", "look_uniques", {"rank": True, "limit": 5000, "full": True}),
        Case("uniques, belts with life", "look_uniques", {"slot": "Belt", "query": "life", "limit": 50}),
        Case("bases", "look_bases", {"rank": True, "limit": 5000}),
        Case("mods for rings", "look_mods", {"item_type": "Ring", "rank": True, "limit": 5000}),
        Case("mods with spirit", "look_mods", {"query": "spirit", "limit": 200}),
        Case("runes", "look_mods", {"kind": "Runes", "limit": 200}),
        Case("spectres", "look_spectres", {"rank": True, "limit": 5000}),
        Case("summoned minions", "look_spectres", {"summoned": True, "limit": 200}),
        *_pages("crafting", "look_crafting", 3, 200),
    ]


def xml_cases(xml: str, level: Optional[int]) -> List[Case]:
    """Requests that carry the build themselves."""
    return [
        Case("calculation", "calc", {"xml": xml, "groups": True, "flags": True}),
        Case("skill options", "skill_options", {"xml": xml}),
        Case("party export", "party_export", {"xml": xml, "flags": True}),
        Case("banners", "banner_facts", {"xml": xml}),
        Case("sets switched on a copy", "set_variant", {"xml": xml, "tree": 1}),
        Case("at an earlier level", "lvl_check", {"xml": xml, "level": max(1, (level or 60) * 2 // 3), "export": True}),
    ]


def open_build_cases(build: Build, xml: str) -> List[Case]:
    """Requests about the build a PoB has open."""
    worn = build.items.worn()
    slots = [slot for slot in worn if not slot.startswith("Jewel ")]
    taken = sorted(build.tree.nodes())
    cases = [
        Case("facts", "info", {}), Case("the build's XML", "read", {}),
        Case("passives taken", "look_taken", {}), Case("sets", "set_list", {}),
        Case("warnings", "look_warnings", {}), Case("quest rewards", "look_quests", {}),
        *_pages("configuration", "look_config", 4, 200),
        Case("configuration, relevant", "look_config", {"relevant_only": True, "limit": 200}),
        Case("passives taken, with stats", "look_passives", {"taken": True, "rank": True, "limit": 5000}),
        Case("all passives", "look_passives", {"rank": True, "limit": 5000}),
        Case("weapon-set passives", "look_weapon_set", {"ids": taken[:200]}),
        Case("anoints", "look_anoints", {"rank": True, "limit": 5000}),
        Case("spare jewels and items", "look_spares", {"slots": slots, "level": 100, "rank": True, "limit": 5000}),
        Case("path to two notables", "look_path", {"nodes": ["Heavy Ammunition", "Lord of Horrors"]}),
        Case("routes", "look_route", {"node": "Lord of Horrors"}),
        Case("boss skills", "look_bosses", {"limit": 50}),
        Case("boss skills, uber", "look_bosses", {"limit": 5, "tier": "uber"}),
    ]
    for slot in slots:
        cases.append(Case(f"runes for {slot}", "look_runes", {"slot": slot, "rank": True, "limit": 5000}))
        cases.append(Case(f"crafts for {slot}", "look_crafts", {"slot": slot, "rank": True, "limit": 5000}))
    texts = []
    for slot in worn:
        item = build.items.get_item(slot)
        if item is not None:
            texts.append(item.raw_text)
            cases.append(Case(f"item in {slot}", "look_item", {"text": item.raw_text}))
    cases.append(Case("item lines PoB cannot read", "look_unread", {"texts": texts}))
    for stat in ("", "TotalDPS", "Life", "Armour", "FireResist", "Spirit", "TotalEHP"):
        cases.append(Case(f"where {stat or 'the numbers'} come(s) from", "look_breakdown", {"stat": stat, "limit": 40}))
    cases.append(Case("TotalDPS in every mode", "look_breakdown", {"stat": "TotalDPS", "buff_mode": "all"}))
    cases.append(Case("Life, unbuffed", "look_breakdown", {"stat": "Life", "buff_mode": "unbuffed"}))
    cases.append(Case("Speed of group 2", "look_breakdown", {"stat": "Speed", "group": 2}))
    for name in ("support", "bow"):
        cases.append(Case(f"Power Report against {name}", "power_report",
                          {"xml": (BUILDS / f"{name}.xml").read_text(encoding="utf-8"), "rank": True, "limit": 5000}))
    cases.append(Case("Power Report for Life", "power_report",
                      {"xml": (BUILDS / "support.xml").read_text(encoding="utf-8"), "stat": "Life", "limit": 200}))
    return cases


def _spread(items: List[Any], count: int) -> List[Any]:
    step = max(1, len(items) // count)
    return items[::step][:count]


def make_trials(build: Build, tree: Dict[str, Any], supports: List[Dict[str, Any]], group: int,
                gems: int) -> List[Dict[str, Any]]:
    """A few dozen changes of every kind a what-if session takes."""
    trials: List[Dict[str, Any]] = [{}]
    reach = tree.get("reach") or []
    attributes = ("Strength", "Dexterity", "Intelligence")
    for i, entry in enumerate(_spread(reach, 14)):
        trial: Dict[str, Any] = {"add": entry["path"]}
        if entry.get("attr"):
            trial["attributes"] = {str(node): attributes[i % 3] for node in entry["attr"]}
        trials.append(trial)
    trials += [{"remove": [entry["id"]]}
               for entry in _spread([e for e in tree.get("allocated") or [] if e.get("removable")], 10)]
    ids = [gem.get("id") or gem.get("gem_id") for gem in supports]
    for gem_id in _spread([gem for gem in ids if gem], 8):
        trials.append({"gems": [[group, gems + 1, gem_id]]})
    if gems:
        trials += [{"gems": [[group, 1, True, 10, 0]]}, {"gems": [[group, gems, False]]}]
    worn = [slot for slot in build.items.worn() if not slot.startswith("Jewel ")]
    trials += [{"remove_item": slot} for slot in worn[:6]]
    for slot in worn[-3:]:
        trials.append({"item": {"slot": slot, "text": build.items.get_item(slot).raw_text.rstrip()
                                + "\n+50 to maximum Life"}})
    notables = [entry["id"] for entry in reach if entry.get("type") == "Notable"]
    trials += [{"anoint": {"slot": "Amulet", "node": node}} for node in notables[:3]]
    trials += [{"config": {"enemyIsBoss": tier}} for tier in ("None", "Uber")]
    trials += [{"mods": [line]} for line in ("+100 to maximum Life", "50% increased Damage", "no such modifier")]
    return trials


def what_if(pair: Pair, name: str, xml: str, supports: List[Dict[str, Any]]) -> None:
    """One session in both: trials, a change made, the full calculation, the build it exports."""
    build = Build.loads(xml)
    opened = pair.ask(f"{name}: what-if session", "wi_open", {"xml": xml})
    if None in opened:
        return

    def ask(what: str, command: str, **params: Any) -> Any:
        return pair.ask(f"{name}: {what}", command, *({"session": reply["session"], **params} for reply in opened))[0]

    try:
        tree = ask("reachable passives", "wi_tree", max_cost=3) or {}
        ask("reachable passives, weapon sets", "wi_tree", max_cost=2, weapon_sets=True, nodes=["Lord of Horrors"])
        group = int(opened[0].get("main_group") or 1)
        groups = opened[0].get("groups") or []
        gems = len(groups[group - 1].get("gems") or []) if group <= len(groups) else 0
        trials = make_trials(build, tree, supports, group, gems)
        ask(f"{len(trials)} trials", "wi_eval", trials=trials)
        ask("trials with Full DPS", "wi_eval", trials=trials[1:7], full_dps=True)
        ask("skill groups", "wi_groups")
        change = next((trial for trial in trials if trial.get("add")), {"mods": ["+100 to maximum Life"]})
        ask("full calculation of a change", "wi_check", changes=[change])
        ask("a change made", "wi_apply", change=change)
        ask("trials after it", "wi_eval", trials=trials[7:13])
        ask("allocated tree", "wi_links")
        ask("required level", "wi_level")
        ask("gem groups", "wi_gem_groups")
        ask("its XML", "wi_export")
    finally:
        pair.answers("wi_close", *({"session": reply["session"]} for reply in opened))


def _load_snapshot(pair: Pair, snapshot: Dict[str, Any]) -> bool:
    """Make the snapshot the hidden PoB's own open build."""
    info = snapshot["info"]
    try:
        pair.sides[1].request("worker_load", timeout=TIMEOUT, xml=snapshot["xml"], name=info.get("name"),
                              file=info.get("file") or "")
        return True
    except (BridgeCommandError, NoBuildOpenError) as exc:
        if "unknown cmd" in str(exc).lower():
            pair.report.skip("requests about the open build", "this worker cannot hold an open build (worker_load)")
        else:
            pair.report.compare("loading the open build", "worker_load", {}, {"refused": str(exc)})
        return False


def compare_open(pair: Pair, snapshot: Optional[Dict[str, Any]]) -> None:
    """The build open on screen, and a worker that has its snapshot open."""
    loaded = snapshot is not None and pair.on_screen and _load_snapshot(pair, snapshot)
    # after loading: a worker that has a build open also has PoB's lists of uniques
    print("\nGame data")
    supports: List[Dict[str, Any]] = []
    for case in game_data_cases():
        answers = pair.ask(*case)
        if case.what == "supports" and answers[0]:
            supports = answers[0].get("gems") or []
    if snapshot is None:
        pair.report.skip("the open build", "no build is open in PoB on screen")
        return
    if not pair.on_screen:
        pair.report.skip("requests about the open build", "the reference worker has no build open")
    xml, info = snapshot["xml"], snapshot["info"]
    print(f"\nThe open build ({info.get('name')}, level {info.get('level')})")
    for case in xml_cases(xml, info.get("level")):
        pair.ask(*case)
    if loaded:
        for case in open_build_cases(Build.loads(xml), xml):
            pair.ask(*case)
    what_if(pair, "open build", xml, supports)


def compare_builds(pair: Pair, names: List[str]) -> None:
    supports = pair.answers("look_gems", {"rank": True, "limit": 5000, "support": True})[0]
    supports = [] if isinstance(supports, Refusal) else supports.get("gems") or []
    for name in names:
        print(f"\nReference build {name}")
        xml = (BUILDS / f"{name}.xml").read_text(encoding="utf-8")
        for case in xml_cases(xml, Build.loads(xml).meta.level):
            pair.ask(f"{name}: {case.what}", case.command, case.params)
        what_if(pair, name, xml, supports)


# -- tools -------------------------------------------------------------------------------
class Context(NamedTuple):
    """What the tools' default arguments are made of, from the open build."""

    group: int
    slot: str
    rune_slot: str
    life: int
    other: str
    node: str


CONFIG_CHANGE = [{"type": "config", "name": "enemyIsBoss", "value": "None"}]

#: arguments for each read-only tool, small enough for a full run in minutes
TOOLS: Dict[str, Callable[[Context], Dict[str, Any]]] = {
    "rankings.rank_passives": lambda c: {"max_path_cost": 2, "limit": 8, "verify": 2},
    "rankings.rank_supports": lambda c: {"group": c.group, "limit": 8, "verify": 1},
    "rankings.rank_anoints": lambda c: {"query": "damage", "limit": 5, "verify": 1},
    "rankings.rank_runes": lambda c: {"slot": c.rune_slot, "limit": 5, "verify": 1},
    "rankings.rank_items": lambda c: {"verify": 1},
    "rankings.rank_item_mods": lambda c: {"slot": c.slot, "verify": 1},
    "rankings.rank_allocated": lambda c: {"limit": 8, "verify": 1},
    "rankings.stat_sensitivity": lambda c: {"verify": 1},
    "rankings.rank_spirit": lambda c: {"limit": 5, "verify": 1},
    "jewels.rank_jewel_sockets": lambda c: {"jewel": "Rarity: MAGIC\nRuby\nRuby\nImplicits: 0\n"
                                                     "10% increased Fire Damage", "max_path_cost": 3},
    "compare.compare_changes": lambda c: {"changes": CONFIG_CHANGE},
    "compare.compare_options": lambda c: {"options": {"map": CONFIG_CHANGE,
                                                      "level 90": [{"type": "level", "value": 90}]}},
    "compare.evaluate_many": lambda c: {"trials": [{"name": "life", "mods": ["+100 to maximum Life"]},
                                                   {"name": "map", "config": {"enemyIsBoss": "None"}},
                                                   {"name": "bare", "remove_item": c.slot}], "verify": 2},
    "compare.diff_builds": lambda c: {"a": c.other},
    "compare.compare_power": lambda c: {"other": c.other, "limit": 30},
    "optimise.optimize_tree": lambda c: {"metric": "TotalEHP", "respec": 1, "max_path_cost": 3, "candidates": 1},
    "optimise.party_apply": lambda c: {"support": c.other},
    "compare.compare_builds": lambda c: {"a": c.other},
    "checks.build_warnings": lambda c: {},
    "checks.explain_stat": lambda c: {"stat": "Life"},
    "checks.evaluate_scenarios": lambda c: {},
    "checks.audit_config": lambda c: {},
    "checks.analyze_build": lambda c: {"top": 1},
    "solve.solve_for": lambda c: {"metric": "Life", "target": c.life + 200, "modifier": "+# to maximum Life"},
    "solve.fix_gaps": lambda c: {"max_path_cost": 1, "passives": 1},
    "sets.compare_sets": lambda c: {"options": [{"name": "first tree", "tree": 1}]},
    "sets.get_notes": lambda c: {},
    "build.get_build": lambda c: {"stored_items": True},
    "build.get_build_xml": lambda c: {},
    "build.get_stats": lambda c: {},
    "build.get_item": lambda c: {"slot": c.slot},
    "build.skill_options": lambda c: {},
    "build.list_sets": lambda c: {},
    "build.list_config": lambda c: {"relevant_only": False, "limit": 200},
    "optimise.party_export": lambda c: {},
    "party.rank_party": lambda c: {"support": c.other, "leave_out": True, "max_seconds": 300},
    "game_data.find_gems": lambda c: {"query": "lightning"},
    "game_data.gem_info": lambda c: {"name": "Spark", "level": 18},
    "game_data.find_spectres": lambda c: {"recommended": True},
    "game_data.spectre_info": lambda c: {"name": "Vaal Guard"},
    "game_data.find_uniques": lambda c: {"slot": "Belt", "full": True},
    "game_data.find_bases": lambda c: {"type": "Helmet"},
    "game_data.find_mods": lambda c: {"query": "life", "item_type": "Ring"},
    "game_data.find_crafting": lambda c: {"query": "life"},
    "game_data.find_boss_skills": lambda c: {"limit": 5},
    "game_data.find_passives": lambda c: {"query": "life", "type": "Notable", "unallocated": True},
    "game_data.passive_path": lambda c: {"node": c.node},
    "game_data.find_routes": lambda c: {"node": c.node},
}


def chosen_tools(wanted: str) -> List[str]:
    names: List[str] = []
    for want in (part.strip() for part in wanted.split(",")):
        found = [name for name in TOOLS if want in ("all", name, *name.split("."))]
        if not found:
            modules = sorted({name.split(".")[0] for name in TOOLS})
            raise ValueError(f"no default arguments for {want!r}; modules are {', '.join(modules)}, tools "
                             + ", ".join(name.split(".")[1] for name in TOOLS))
        names += [name for name in found if name not in names]
    return names


def tool_context(snapshot: Dict[str, Any], library: Dict[str, Any]) -> Context:
    xml = snapshot["xml"]
    build = Build.loads(xml)
    worn = [slot for slot in build.items.worn() if not slot.startswith("Jewel ")]
    sockets = [slot for slot in worn if "Sockets:" in build.items.get_item(slot).raw_text]
    life = re.search(r'<PlayerStat\b(?=[^>]*\bstat="Life")[^>]*\bvalue="([\d.]+)"', xml)
    is_open = str(snapshot["info"].get("file") or "").replace("\\", "/").lower()
    saved = sorted(entry["path"] for entry in library.get("entries") or [] if entry.get("kind") == "build")
    others = [path for path in saved if not is_open.endswith("/" + path.replace("\\", "/").lower())]
    return Context(group=build.meta.main_socket_group, slot=worn[0] if worn else "Helmet",
                   rune_slot=(sockets or worn or ["Helmet"])[0], life=int(float(life.group(1))) if life else 1000,
                   other=(others or saved or [""])[0], node="Lord of Horrors")


def child(mode: str) -> int:
    """Runs in a process of its own: call the tools of stdin's JSON and answer one line for each."""
    import importlib

    asked = json.loads(sys.stdin.buffer.read())
    out, sys.stdout = sys.stdout, sys.stderr  # whatever a tool prints stays out of the answers

    def say(message: Dict[str, Any]) -> None:
        out.write(json.dumps(message, default=str) + "\n")
        out.flush()

    counts: Counter = Counter()
    request = Bridge.request

    def counted(self: Bridge, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        counts["hidden" if isinstance(self, engine.Worker) else "screen"] += 1
        return request(self, *args, **kwargs)

    Bridge.request = counted  # type: ignore[method-assign]
    if mode == "hidden":
        started = time.perf_counter()
        try:
            from pob2_mcp import background
            with background.hidden(""):
                background.bridge().request("info")
            say({"start": time.perf_counter() - started})
        except Exception as exc:  # noqa: BLE001 - each tool then says for itself where it ran
            say({"start_error": f"{type(exc).__name__}: {exc}"})
    for name, args in asked:
        module, function = name.split(".")
        call = getattr(importlib.import_module(f"pob2_mcp.tools.{module}"), function)
        parameters = inspect.signature(call).parameters
        # compare_builds and diff_builds name their builds as `a` and `b`
        converted = "build" in parameters and parameters["build"].default == "" or {"a", "b"} <= set(parameters) \
            or function == "rank_party"  # `carry` and `support` name its builds
        if mode == "hidden" and not converted:
            say({"tool": name, "converted": False})
            continue
        counts.clear()
        started = time.perf_counter()
        answer = call(**args)
        say({"tool": name, "converted": converted, "answer": answer, "seconds": time.perf_counter() - started,
             "requests": dict(counts)})
    return 0


def run_tools(mode: str, calls: List[Tuple[str, Dict[str, Any]]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Each tool's answer from a new process, and what it said about the hidden PoB's start."""
    env = {key: value for key, value in os.environ.items() if key != "POB2_MCP_WORKERS"}
    env.update(PYTHONPATH=str(SRC), PYTHONIOENCODING="utf-8")
    if mode == "screen":
        env["POB2_MCP_WORKERS"] = "0"
    process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--child", mode], env=env,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert process.stdin and process.stdout
    process.stdin.write(json.dumps(calls).encode())
    process.stdin.close()
    answers, start = {}, {}
    for line in process.stdout:
        message = json.loads(line)
        if "tool" in message:
            answers[message["tool"]] = message
            if message["converted"] or mode == "screen":
                print(f"  {message['tool']} with PoB {mode if mode == 'hidden' else 'on screen'}: "
                      f"{message['seconds']:.1f} s")
        else:
            start = message
    if process.wait():
        print(f"  the process that calls the tools ({mode}) ended with an error")
    return answers, start


def compare_tools(report: Report, names: List[str], context: Context, screen_only: bool) -> None:
    calls = [(name, TOOLS[name](context)) for name in names]
    if screen_only:
        print("\nTools, only with PoB on screen")
        for name, message in run_tools("screen", calls)[0].items():
            answer = message["answer"]
            if isinstance(answer, dict) and answer.get("error"):
                print(f"  {name} gave an error: {_short(answer['error'])}")
        return
    print("\nTools")
    hidden, start = run_tools("hidden", calls)
    if "start" in start:
        print(f"  the hidden PoB started and loaded the open build in {start['start']:.1f} s")
    elif "start_error" in start:
        print(f"  the hidden PoB did not start: {start['start_error']}")
    in_hidden = [call for call in calls if hidden.get(call[0], {}).get("requests", {}).get("hidden")]
    screen = run_tools("screen", in_hidden)[0] if in_hidden else {}
    print("\nCompared")
    for name, _args in calls:
        message = hidden.get(name)
        if message is None:
            report.skip(name, "its process stopped before it")
        elif not message["converted"]:
            report.skip(name, "not converted (no `build` parameter)")
        elif not message["requests"].get("hidden"):
            answer = message["answer"]
            why = answer.get("slower_because") or answer.get("error") if isinstance(answer, dict) else None
            report.skip(name, f"it did not use the hidden PoB: {why or 'no reason given'}")
        elif name not in screen:
            report.skip(name, "it did not run with PoB on screen")
        else:
            sides = [screen[name]["answer"], message["answer"]]
            if all(isinstance(side, dict) for side in sides) and sum("build" in side for side in sides) == 1:
                sides = [{k: v for k, v in side.items() if k != "build"} for side in sides]
            times = f" (screen {screen[name]['seconds']:.1f} s, hidden {message['seconds']:.1f} s)"
            if isinstance(message["answer"], dict) and message["answer"].get("slower_because"):
                report.skip(name, f"PoB on screen took over: {message['answer']['slower_because']}")
            elif sides[0] == sides[1] and isinstance(sides[0], dict) and sides[0].get("error"):
                report.refused.append(f"{name}: {_short(sides[0]['error'])}")
            else:
                report.compare(name, f"tool {name}", *sides, extra=times)


# -- nothing may change ------------------------------------------------------------------
def folder_hashes(folder: Path) -> Dict[str, str]:
    return {path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(folder.rglob("*")) if path.is_file()}


def read_open_build(screen: Bridge) -> Optional[Dict[str, Any]]:
    """The open build's facts and XML; None when none is open."""
    info = screen.info()
    if not info.get("open"):
        return None
    return {"info": {key: value for key, value in info.items() if key not in ("id", "ok")}, "xml": screen.read()}


def open_build_facts(snapshot: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if snapshot is None:
        return {"open": False}
    info = snapshot["info"]
    return {"name": info.get("name"), "file": info.get("file"), "unsaved changes": info.get("dirty"),
            "open_id": info.get("open_id"),
            "content": hashlib.sha256(json.dumps(_xml_tree(snapshot["xml"]), sort_keys=True).encode()).hexdigest()[:16]}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Compare Path of Building on screen with the hidden one")
    parser.add_argument("builds", nargs="*", help="reference builds, without the open build (default: all)")
    parser.add_argument("--part", choices=("open", "builds"), help="only this part of the bridge requests")
    parser.add_argument("--tools", metavar="NAMES", help="compare these tools instead: modules, tools or all")
    parser.add_argument("--screen-only", action="store_true",
                        help="with --tools: only call them with PoB on screen, to check their arguments")
    parser.add_argument("--reference", choices=("screen", "worker"), default="screen", help="what to compare with")
    parser.add_argument("--strict-order", action="store_true", help="another order is a difference too")
    parser.add_argument("--max-lines", type=int, default=12, help="lines shown per request (default 12)")
    parser.add_argument("--verbose", action="store_true", help="also print the requests that are the same")
    parser.add_argument("--child", choices=("screen", "hidden"), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        return child(args.child)
    sys.stdout.reconfigure(errors="replace", line_buffering=True)  # type: ignore[union-attr]

    available = [path.stem for path in sorted(BUILDS.glob("*.xml"))]
    unknown = [name for name in args.builds if name not in available]
    if unknown:
        print(f"no reference build called {', '.join(unknown)}; there are: {', '.join(available)}")
        return 2
    try:
        names = chosen_tools(args.tools) if args.tools else []
    except ValueError as exc:
        print(exc)
        return 2

    report = Report(args.max_lines, args.strict_order, args.verbose)
    screen: Optional[Bridge] = None
    try:
        screen = Bridge(timeout=TIMEOUT).connect()
        on_screen = screen.ping().get("bridge")
    except LiveError as exc:
        screen = None
        if args.reference == "screen" or names:
            print(f"Path of Building on screen could not be reached: {exc}")
            return 2
        print("Path of Building on screen could not be reached: only workers are compared")
        return _compare(args, names, available, report, None, None, {})
    mine = control.bridge_file_version()
    print(f"bridge on screen {on_screen}, bridge of the hidden PoB {mine}" + (
        "" if on_screen == mine else ": not the same, so a difference can come from that (see --reference worker)"))
    changed: List[str] = []
    try:
        library = screen.request("lib_list", timeout=TIMEOUT)
        folder = Path(library["root"])
        files, before = folder_hashes(folder), read_open_build(screen)
        try:
            code = _compare(args, names, available, report, screen, before, library)
        finally:  # also after an error or Ctrl+C
            changed = _what_changed(screen, folder, files, before)
            if changed:
                print("\nSomething changed while this ran (by this check, or by someone using PoB):")
                for line in changed:
                    print(f"  {line}")
            else:
                print(f"\nunchanged: {len(files)} file(s) in PoB's build folder, and the build open on screen")
    except LiveError as exc:
        print(f"the check stopped: {exc}")
        code = 2
    finally:
        screen.close()
    return 1 if changed else code


def _compare(args: argparse.Namespace, names: List[str], available: List[str], report: Report,
             screen: Optional[Bridge], before: Optional[Dict[str, Any]], library: Dict[str, Any]) -> int:
    if names:
        if before is None:
            print("the tools need a build open in Path of Building")
            return 2
        compare_tools(report, names, tool_context(before, library), args.screen_only)
        return 0 if args.screen_only else report.finish()

    options = version = None
    if screen is not None:
        options, version = str(screen.eval(engine._OPTIONS)), screen.eval(engine._VERSION)
    workers: List[engine.Worker] = []
    try:
        for _ in range(2 if args.reference == "worker" else 1):
            workers.append(start_worker(options, version))
        reference = workers[1] if args.reference == "worker" else screen
        assert reference is not None
        print(f"comparing {'a second worker' if args.reference == 'worker' else 'PoB on screen'} with the hidden PoB"
              f" (Path of Building {version or control.installed_version()['version']})")
        pair = Pair(reference, workers[0], report, on_screen=args.reference == "screen")
        if args.part != "builds" and not args.builds:
            compare_open(pair, before)
        if args.part != "open":
            compare_builds(pair, args.builds or available)
        print(f"\nseconds waited: reference {pair.seconds[0]:.1f}, hidden {pair.seconds[1]:.1f}")
        return report.finish()
    except LiveError as exc:
        print(f"the check stopped: {exc}")
        report.finish()
        return 1 if report.different else 2
    finally:
        for worker in workers:
            worker.close()


def _what_changed(screen: Bridge, folder: Path, files: Dict[str, str], before: Optional[Dict[str, Any]]) -> List[str]:
    lines = []
    now = folder_hashes(folder)
    for name in sorted(set(files) | set(now)):
        if files.get(name) != now.get(name):
            lines.append(f"{name}: " + ("new" if name not in files else "gone" if name not in now else "changed"))
    try:
        was, is_now = open_build_facts(before), open_build_facts(read_open_build(screen))
    except LiveError as exc:
        return lines + [f"the build open on screen could not be read again: {exc}"]
    return lines + [f"the open build's {key}: {was.get(key)} -> {is_now.get(key)}"
                    for key in dict.fromkeys([*was, *is_now]) if was.get(key) != is_now.get(key)]


if __name__ == "__main__":
    raise SystemExit(main())
