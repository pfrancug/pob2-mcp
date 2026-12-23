"""The Party tab of a build file: what PoB imported from support builds.

PoB keeps a build's Party tab in ``<Party>`` as ``<ImportedBuffs name="...">`` blocks,
each holding the text another build exported with "Export Support" (PartyTab.lua:
Save/Load). This module only moves that text between files; PoB parses it when it
loads the build, and every number comes from PoB's calculation.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from lxml import etree

from .api import Build
from .xmlio import append_child

#: the section names PoB's Party tab reads, in the order it writes them
SECTIONS = ("PartyMemberStats", "Aura", "Curse", "Warcry Skills", "Link Skills", "EnemyConditions", "EnemyMods")


def imported(build: Build) -> List[Dict[str, str]]:
    """The Party tab's imported sections, as ``[{"name", "text"}]``."""
    party = build.document.section("Party")
    if party is None:
        return []
    return [{"name": el.get("name") or "", "text": el.text or ""}
            for el in party if el.tag == "ImportedBuffs"]


def _remove(element: Any) -> None:
    parent, previous = element.getparent(), element.getprevious()
    if element.getnext() is None:
        if previous is not None:
            previous.tail = element.tail
        else:
            parent.text = element.tail
    parent.remove(element)


def set_imported(build: Build, sections: Sequence[Mapping[str, str]]) -> Dict[str, Any]:
    """Replace the Party tab's imported sections with `sections` (empty clears it), the
    way PoB's Party tab import with destination "All" and Append off does."""
    for s in sections:
        if s.get("name") not in SECTIONS:
            raise ValueError(f"PoB's Party tab has no section {s.get('name')!r}")
    before = [s["name"] for s in imported(build)]
    party = build.document.ensure_section("Party")
    for el in [el for el in party if el.tag == "ImportedBuffs"]:
        _remove(el)
    for s in sections:
        if not s.get("text"):
            continue
        el = etree.Element("ImportedBuffs")
        el.set("name", s["name"])
        append_child(party, el)
        el.text = s["text"]  # verbatim: PoB reads the block's text as it is
    build.document.touch()
    build._touch()  # noqa: SLF001 - package internal: drop the cached model
    return {"party_before": before, "party_after": [s["name"] for s in sections if s.get("text")]}


# -- single effects in the exported text -----------------------------------------------
# PartyTab.lua exportBuffs writes each aura, curse, warcry and link as a block (name,
# effect, for a curse whether it is a mark, one modifier per line, "---"), and the other
# sections line by line. Each line is given to the effect it belongs to; leaving an effect
# out is dropping its lines. No number is read as anything but text to show.

_BLOCKS = {"Aura": "Aura", "Curse": "Curse", "Warcry Skills": "Warcry", "Link Skills": "Link"}
#: (kind, name) of an effect
Key = Tuple[str, str]


def _block_owners(section: str, lines: Sequence[str]) -> List[Optional[Key]]:
    owners: List[Optional[Key]] = []
    current: Optional[Key] = None
    inside, limit_next = "", section == "Curse"
    for line in lines:
        owner: Optional[Key] = None
        if "---" in line and line != "---":
            pass  # a comment line
        elif not inside:
            if limit_next and line:
                limit_next = False
            elif line and line != "---":
                inside = line
                if line not in ("extraAura", "otherEffects"):
                    # PoB writes an aura's effect on enemies as a second block, "<name>_Debuff"
                    current = owner = (_BLOCKS[section], line.replace("_Debuff", ""))
        elif line == "---":
            owner, current, inside = current, None, ""
        elif inside == "otherEffects":
            owner = ("Buff", line.split("|")[0])
        elif inside == "extraAura":
            parts = line.split("|")
            # PoB's import skips minion modifiers
            if len(parts) >= 4 and "MinionModifier|LIST" not in line:
                owner = ("Extra aura effect", f"{parts[2]} from {re.sub(r'^Item:[0-9]+:', '', parts[1])}")
        else:
            owner = current
        owners.append(owner)
    return owners


def _owners(section: str, lines: Sequence[str]) -> List[Optional[Key]]:
    """For each line of a section, the effect it belongs to (None: no single effect)."""
    if section in _BLOCKS:
        return _block_owners(section, lines)
    if section == "EnemyConditions":
        return [("Enemy condition", line.replace("Condition:", "")) if line else None for line in lines]
    if section == "EnemyMods":
        owners: List[Optional[Key]] = []
        name = ""
        for line in lines:
            if "|" not in line:
                name = line
            owners.append(("Enemy modifier", name) if name else None)
        return owners
    if section == "PartyMemberStats":
        return [("Party rule", line) if line and "=" not in line else None for line in lines]
    return [None] * len(lines)


def effects(sections: Iterable[Mapping[str, str]]) -> Dict[Key, List[str]]:
    """Every single effect in the exported text, with its lines."""
    out: Dict[Key, List[str]] = {}
    for section in sections:
        lines = section["text"].split("\n")
        for line, owner in zip(lines, _owners(section["name"], lines)):
            if owner is not None:
                out.setdefault(owner, []).append(line)
    return out


def without(sections: Iterable[Mapping[str, str]], keys: Iterable[Key]) -> List[Dict[str, str]]:
    """The exported text with the effects in `keys` left out."""
    gone = set(keys)
    out = []
    for section in sections:
        lines = section["text"].split("\n")
        kept = [line for line, owner in zip(lines, _owners(section["name"], lines)) if owner not in gone]
        out.append({"name": section["name"], "text": "\n".join(kept)})
    return out


def find_effects(known: Iterable[Key], wanted: str) -> List[Key]:
    """The effects called `wanted` (a name, or "kind: name" when two kinds share it)."""
    text = str(wanted).strip().lower()
    known = list(known)
    found = [k for k in known if text in (k[1].lower(), f"{k[0]}: {k[1]}".lower())]
    if not found:
        listed = "; ".join(f"{kind}: {name}" for kind, name in known) or "nothing"
        raise ValueError(f"the support gives no effect called {wanted!r}; it gives: {listed}")
    return found


def _shown(key: Key, lines: Sequence[str]) -> Any:
    """The number PoB wrote for an effect: a block's effect in percent, a modifier's value."""
    if key[0] in _BLOCKS.values():
        text = lines[1] if len(lines) > 1 else ""
    elif key[0] == "Buff":
        text = (lines[0].split("|") + ["", ""])[1]
    else:
        values = [line for line in lines if "|" in line]
        text = values[0].split("|")[0] if len(values) == 1 else ""
    try:
        return float(text)
    except ValueError:
        return None


def describe_change(before: Iterable[Mapping[str, str]], after: Iterable[Mapping[str, str]]) -> List[Dict[str, Any]]:
    """What differs between two exports, effect by effect."""
    def plain(lines: Sequence[str]) -> List[str]:
        return [re.sub(r"Item:[0-9]+:", "Item:", line) for line in lines]  # item numbers differ between copies
    old, new = effects(before), effects(after)
    out: List[Dict[str, Any]] = []
    for key in list(old) + [k for k in new if k not in old]:
        row: Dict[str, Any] = {"kind": key[0], "name": key[1]}
        if key not in new:
            row["what"] = "gone"
        elif key not in old:
            row["what"] = "new"
        elif plain(old[key]) != plain(new[key]):
            row["what"] = "changed"
        else:
            continue
        a, b = (_shown(key, side[key]) if key in side else None for side in (old, new))
        if a != b:
            row.update({k: v for k, v in (("before", a), ("after", b)) if v is not None})
        out.append(row)
    return out


__all__ = ["SECTIONS", "describe_change", "effects", "find_effects", "imported", "set_imported", "without"]
