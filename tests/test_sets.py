"""Set tools: picking a set, what is sent to PoB."""

from __future__ import annotations

import pytest

from pob2_mcp.tools import sets

LIST = [{"id": 1, "name": "Default", "active": True}, {"id": 3, "name": "Boss gear"},
        {"id": 4, "name": "Boss gear two"}]


def test_pick_set_by_id_name_and_part():
    assert sets._pick_set(LIST, "3", "items")["name"] == "Boss gear"
    assert sets._pick_set(LIST, "boss gear", "items")["id"] == 3
    assert sets._pick_set(LIST, "two", "items")["id"] == 4
    with pytest.raises(ValueError, match="more than one item set"):
        sets._pick_set(LIST, "boss", "items")
    with pytest.raises(ValueError, match="the build has: 1 Default"):
        sets._pick_set(LIST, "maps", "items")


@pytest.mark.parametrize("args, message", [
    (("flasks", "create"), "kind must be"),
    (("items", "move"), "action must be"),
    (("items", "delete"), "say which item set"),
    (("config", "create"), "give a name"),
])
def test_manage_set_refuses_before_touching_pob(args, message):
    assert message in sets.manage_set(*args)["error"]
