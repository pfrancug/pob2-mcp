"""The Party tab of a build file: what PoB imported from support builds.

PoB keeps a build's Party tab in ``<Party>`` as ``<ImportedBuffs name="...">`` blocks,
each holding the text another build exported with "Export Support" (PartyTab.lua:
Save/Load). This module only moves that text between files; PoB parses it when it
loads the build, and every number comes from PoB's calculation.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence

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


__all__ = ["SECTIONS", "imported", "set_imported"]
