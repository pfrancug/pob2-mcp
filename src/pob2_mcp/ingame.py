"""Numbers read in the game, kept next to Path of Building's for the same builds.

A *test* compares two or more options (say two runes) by one PoB stat. Each option holds
the number the player read in game, PoB's number for that option's build when it was
recorded, and that build's XML, so PoB can calculate it again after an update. One JSON
file per test in ``.state/ingame/``. Nothing is calculated here: the module stores the
numbers, compares them, and says whether PoB and the game pick the same option.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .control import STATE_DIR

INGAME_DIR = STATE_DIR / "ingame"
_lock = threading.Lock()


def number(value: Any) -> Optional[float]:
    """`value` when it is a usable number, otherwise None."""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return value
    return None


def _path(test: str) -> Path:
    """The test's file. Named by a hash, so any test name works and case does not matter."""
    key = " ".join(test.split()).casefold()
    if not key:
        raise ValueError("give the test a name, e.g. \"sceptre rune\"")
    return INGAME_DIR / f"{hashlib.sha256(key.encode('utf-8')).hexdigest()[:16]}.json"


def _read(path: Path) -> Dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"the in-game results file {path} cannot be read: {exc}") from exc


def _write(path: Path, record: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(record), encoding="utf-8")
    os.replace(temporary, path)


def load(test: str) -> Optional[Dict[str, Any]]:
    path = _path(test)
    return _read(path) if path.exists() else None


def load_all() -> List[Dict[str, Any]]:
    """Every recorded test, the most recently changed first."""
    records = [_read(path) for path in INGAME_DIR.glob("*.json")] if INGAME_DIR.exists() else []
    return sorted(records, key=lambda r: r.get("at") or 0, reverse=True)


def check_same(record: Dict[str, Any], stat: str, skill: str, less_is_better: Optional[bool]) -> None:
    """Refuse options measured by something else than the test's other options."""
    for key, wanted in (("stat", stat), ("skill", skill), ("less_is_better", less_is_better)):
        if wanted not in ("", None) and wanted != record[key]:
            raise ValueError(f"the test {record['test']!r} already compares by {key} = {record[key]!r}, "
                             f"not {wanted!r}; use another test name. Nothing was recorded")


def store(test: str, *, stat: str, skill: str, less_is_better: bool,
          options: Dict[str, Dict[str, Any]], note: str = "") -> Dict[str, Any]:
    """Add options to a test (made when new). An option of the same name is replaced; its
    earlier in-game number comes back in ``replaced``."""
    with _lock:
        now = time.time()
        record = load(test)
        if record is None:
            record = {"test": " ".join(test.split()), "stat": stat, "skill": skill,
                      "less_is_better": less_is_better, "note": "", "created": now, "options": {}}
        check_same(record, stat, skill, less_is_better)
        replaced = {name: record["options"][name]["in_game"] for name in options if name in record["options"]}
        for name, option in options.items():
            record["options"][name] = {**option, "at": now}
        if note:
            record["note"] = note
        record["at"] = now
        _write(_path(test), record)
    return {"record": record, "replaced": replaced}


def update_pob(test: str, values: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Put newly calculated PoB numbers into a test's options."""
    with _lock:
        record = load(test)
        if record is None:
            raise ValueError(f"no in-game results are recorded for {test!r}")
        for name, value in values.items():
            if name in record["options"]:
                record["options"][name].update(value)
        _write(_path(test), record)
    return record


def delete(test: str, option: str = "") -> Dict[str, Any]:
    """Remove one option, or the whole test (also when its last option goes)."""
    with _lock:
        record = load(test)
        if record is None:
            raise ValueError(f"no in-game results are recorded for {test!r}")
        if option:
            if option not in record["options"]:
                raise ValueError(f"{record['test']!r} has no option {option!r}; it has: "
                                 + ", ".join(record["options"]))
            del record["options"][option]
        if option and record["options"]:
            record["at"] = time.time()
            _write(_path(test), record)
            return {"test": record["test"], "deleted": option, "left": list(record["options"])}
        _path(test).unlink()
    return {"test": record["test"], "deleted": option or "the whole test", "left": []}


# -- PoB against the game ------------------------------------------------------------------

def _percent(value: Optional[float], base: Optional[float]) -> Optional[float]:
    if value is None or not base:
        return None
    return round((value - base) / abs(base) * 100, 2)


def _winners(values: Dict[str, float], less_is_better: bool, tolerance: float) -> List[str]:
    """The best option, with those at most `tolerance` percent behind it."""
    best = min(values.values()) if less_is_better else max(values.values())
    return [name for name, value in values.items() if abs(value - best) <= abs(best) * tolerance / 100]


def _shift(rows: List[Dict[str, Any]], name: str, key: str) -> str:
    percent = next(row for row in rows if row["option"] == name).get(key)
    return "" if percent is None else f" ({percent:+g}%)"


def disagreements(limit: int = 5) -> List[Dict[str, str]]:
    """The recorded tests where the game picked another option than PoB, newest first: what a
    search ranked by PoB's numbers should be read against. Never raises."""
    out: List[Dict[str, str]] = []
    try:
        for record in load_all():
            found = compare(record)
            if found.get("verdict") == "disagree":
                out.append({"test": found["test"], "stat": found["stat"], "summary": found["summary"]})
    except Exception:  # noqa: BLE001 - a damaged record must not cost a search its results
        pass
    return out[:limit]


def compare(record: Dict[str, Any], tolerance: float = 1.0) -> Dict[str, Any]:
    """The test as rows (the game's number beside PoB's, each with its percent change from
    the test's first option) and whether both pick the same option:

    ``agree``, ``disagree``, ``pob_sees_no_difference``, ``no_difference_in_game``, or
    ``not_enough`` with fewer than two options that have both numbers.
    """
    options, less = record["options"], bool(record.get("less_is_better"))
    names = list(options)
    first = options[names[0]] if names else {}
    rows = []
    for name in names:
        option = options[name]
        row = {"option": name, "in_game": option["in_game"], "pob": option.get("pob")}
        if name != names[0]:
            row["in_game_percent"] = _percent(number(option["in_game"]), number(first["in_game"]))
            row["pob_percent"] = _percent(number(option.get("pob")), number(first.get("pob")))
        for key in ("build", "support", "applied", "note", "pob_version", "pob_error"):
            if option.get(key):
                row[key] = option[key]
        row["recorded"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(option.get("at") or 0))
        rows.append(row)
    out: Dict[str, Any] = {"test": record["test"], "stat": record["stat"]}
    if record.get("skill"):
        out["skill"] = record["skill"]
    if less:
        out["less_is_better"] = True
    if record.get("note"):
        out["note"] = record["note"]
    out["options"] = rows
    if names:
        out["percent_against"] = names[0]
    out.update(_verdict(rows, less, tolerance))
    versions = sorted({option["pob_version"] for option in options.values() if option.get("pob_version")})
    if len(versions) > 1:
        out["warning"] = (f"PoB's numbers come from different PoB versions ({', '.join(versions)}); "
                          "ingame_results with recalculate=true measures them all again")
    return out


def _verdict(rows: List[Dict[str, Any]], less: bool, tolerance: float) -> Dict[str, Any]:
    both = [r for r in rows if number(r["in_game"]) is not None and number(r["pob"]) is not None]
    if len(both) < 2:
        return {"verdict": "not_enough",
                "summary": "At least two options with both an in-game and a PoB number are needed to compare."}
    game = _winners({r["option"]: r["in_game"] for r in both}, less, tolerance)
    pob = _winners({r["option"]: r["pob"] for r in both}, less, tolerance)
    in_game, in_pob = " and ".join(game), " and ".join(pob)
    out: Dict[str, Any] = {"best_in_game": game, "best_in_pob": pob}
    if len(game) == len(both):
        verdict = "no_difference_in_game"
        text = f"In game the options are within {tolerance:g}% of each other, so the game names no winner."
        if len(pob) < len(both):
            text += f" PoB prefers {in_pob}{_shift(rows, pob[0], 'pob_percent') if len(pob) == 1 else ''}."
    elif len(pob) == len(both):
        verdict = "pob_sees_no_difference"
        text = (f"In game {in_game} is best, but PoB's numbers are within {tolerance:g}% of each other: "
                "PoB may not count what makes the difference.")
    elif set(game) & set(pob):
        verdict = "agree"
        text = f"PoB and the game agree: {' and '.join(n for n in game if n in pob)} is best."
    else:
        verdict = "disagree"
        text = f"PoB and the game disagree: PoB prefers {in_pob}, but in game {in_game} is best."
        ours = [r for r in both if r["option"] != both[0]["option"] and r.get("in_game_percent") is not None
                and r.get("pob_percent") is not None]
        if len(both) == 2 and ours and both[0] is rows[0]:
            text += (f" {ours[0]['option']} against {rows[0]['option']}: {ours[0]['pob_percent']:+g}% in PoB, "
                     f"{ours[0]['in_game_percent']:+g}% in game.")
        text += " Trust the game's result for this choice."
    out.update(verdict=verdict, summary=text)
    return out
