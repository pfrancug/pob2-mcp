"""Set tools: picking a set, what is sent to PoB, and the hidden copies compare_sets makes."""

from __future__ import annotations

from pathlib import Path

import pytest

from pob2_mcp.api import Build
from pob2_mcp.tools import common, sets

LIST = [{"id": 1, "name": "Default", "active": True}, {"id": 3, "name": "Boss gear"},
        {"id": 4, "name": "Boss gear two"}]
XML = (Path(__file__).parent / "live" / "builds" / "support.xml").read_text(encoding="utf-8")


def test_pick_set_by_id_name_and_part():
    assert sets._pick_set(LIST, "3", "items")["name"] == "Boss gear"
    assert sets._pick_set(LIST, "boss gear", "items")["id"] == 3
    assert sets._pick_set(LIST, "two", "items")["id"] == 4
    with pytest.raises(ValueError, match="more than one item set"):
        sets._pick_set(LIST, "boss", "items")
    with pytest.raises(ValueError, match="the build has: 1 Default"):
        sets._pick_set(LIST, "maps", "items")


def test_compare_sets_changes_only_the_hidden_copies(monkeypatch):
    lists = {kind: LIST for kind in sets.KINDS}
    calculated = []

    def fake_calc(xml, fields=None):
        calculated.append(xml)
        return {"stats": {"Life": len(calculated)}, "main_skill_group": 1}

    monkeypatch.setattr(common, "_open_xml", lambda: XML)
    monkeypatch.setattr(common, "_request", lambda command, **params: lists)
    monkeypatch.setattr(common, "_calc", fake_calc)
    answer = sets.compare_sets([{"config": "boss gear", "items": 4, "tree": 3, "skills": 3}])
    assert answer["options"][0]["sets"]["config"] == "Boss gear"
    copy = Build.loads(calculated[1])
    assert copy.tree.element.get("activeSpec") == "3"
    assert copy.items.element.get("activeItemSet") == "4"
    assert copy.skills.element.get("activeSkillSet") == "3"
    assert copy.config.element.get("activeConfigSet") == "3"
    # no Configuration option was written by mistake
    assert "activeConfigSet" not in "".join(
        e.get("name", "") for e in copy.config.element.iter("Input"))
    assert calculated[0] == XML


def test_compare_sets_refuses_an_unknown_key(monkeypatch):
    monkeypatch.setattr(common, "_open_xml", lambda: XML)
    monkeypatch.setattr(common, "_request", lambda command, **params: {kind: LIST for kind in sets.KINDS})
    assert "unknown key gear" in sets.compare_sets([{"gear": "x"}])["error"]


@pytest.mark.parametrize("args, message", [
    (("flasks", "create"), "kind must be"),
    (("items", "move"), "action must be"),
    (("items", "delete"), "say which item set"),
    (("config", "create"), "give a name"),
])
def test_manage_set_refuses_before_touching_pob(args, message):
    assert message in sets.manage_set(*args)["error"]
