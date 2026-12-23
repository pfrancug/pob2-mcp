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


def test_compare_sets_has_pob_switch_hidden_copies(monkeypatch):
    lists = {kind: LIST for kind in sets.KINDS}
    calculated, asked = [], []

    def fake_request(command, **params):
        if command == "set_list":
            return lists
        asked.append((command, params))
        return {"xml": "<PathOfBuilding2/>"}

    def fake_calc(xml, fields=None):
        calculated.append(xml)
        return {"stats": {"Life": len(calculated)}, "main_skill_group": 1}

    monkeypatch.setattr(common, "_open_xml", lambda: XML)
    monkeypatch.setattr(common, "_request", fake_request)
    monkeypatch.setattr(common, "_calc", fake_calc)
    answer = sets.compare_sets([{"config": "boss gear", "items": 4, "tree": 3, "skills": 3}])
    assert answer["options"][0]["sets"]["config"] == "Boss gear"
    assert asked == [("set_variant", {"xml": XML, "config": 3, "items": 4, "tree": 3, "skills": 3})]
    assert calculated == [XML, "<PathOfBuilding2/>"]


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


def test_manage_set_does_not_send_a_parameter_named_id(monkeypatch):
    """"id" is the bridge's request number: a set id under that name broke the reply."""
    sent = {}

    class FakeSession:
        def __init__(self, expect=""):
            self.bridge = None

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def info(self):
            return type("Info", (), {"raw": {}, "file": "x.xml", "name": "x"})()

        def read_xml(self):
            return "<PathOfBuilding2/>"

    def fake_request(command, **params):
        if command == "set_list":
            return {kind: LIST for kind in sets.KINDS}
        sent.update(params)
        return {"set_id": 3}

    monkeypatch.setattr(sets, "LiveSession", FakeSession)
    monkeypatch.setattr(sets.undo, "push", lambda *a, **k: 1)
    monkeypatch.setattr(common, "_guard", lambda: None)
    monkeypatch.setattr(common, "_request", fake_request)
    monkeypatch.setattr(common, "_calc", lambda xml: {"stats": {}})
    answer = sets.manage_set("items", "delete", which="3")
    assert answer["set_id"] == 3 and sent["set"] == 3 and "id" not in sent
