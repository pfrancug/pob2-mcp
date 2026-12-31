"""``rank_jewel_sockets`` with a stand-in for PoB's what-if session."""

from __future__ import annotations

import pytest

from pob2_mcp.api import Build
from pob2_mcp.tools import common, jewels

RUBY = "Rarity: MAGIC\nRuby\nRuby\nImplicits: 0\n+10 to maximum Life"
BIG = "Rarity: RARE\nBig\nRuby\nImplicits: 0\n+50 to maximum Life"


def _xml(jewels, nodes=(1, 2)):
    return ("<PathOfBuilding2><Build level=\"90\"/><Items activeItemSet=\"1\">"
            + "".join(f'<Item id="{n}">{text}</Item>' for n, text in jewels.items())
            + '<ItemSet id="1"/></Items><Tree activeSpec="1"><Spec nodes="' + ",".join(map(str, nodes)) + '"><Sockets>'
            + "".join(f'<Socket nodeId="{n}" itemId="{n}"/>' for n in jewels)
            + "</Sockets></Spec></Tree></PathOfBuilding2>")


class Session:
    """Life is 100, plus each jewel's number times what its socket is good for, plus 1 a passive of the
    path. It takes no jewel out: PoB would refund the passives the jewel holds, for good."""

    good_for = {1: 1, 2: 3, 3: 5}
    points = {"normal_used": 10}
    flags = {"warnings": []}

    def __init__(self, xml, *, fields=None, config=None):
        self.id, self.build = "1", Build.loads(xml)
        self.base = self._stats()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        pass

    @property
    def jewels(self):
        items = self.build.items
        return {int(slot.split()[1]): items.get_item(slot).raw_text.strip() for slot in items.jewel_sockets()}

    def _stats(self):
        return {"Life": 98 + len(self.build.tree.nodes())
                + sum(int(t.split("+")[1].split()[0]) * self.good_for[n] for n, t in self.jewels.items())}

    def tree(self, max_cost, types):
        return {"reach": [{"id": 3, "path": [8, 9, 3]}] if max_cost >= 3 else []}

    def apply(self, change):
        assert list(change) == ["add"]
        for node in change["add"]:
            self.build.allocate(node)
        return self._stats()

    def export(self):
        return self.build.to_xml()

    def _call(self, _command, session, text=None):
        return {"jewel": {"name": "Ring", "type": "Ring"} if "Ring" in (text or "") else
                {"name": "a jewel", "type": "Jewel"},
                "sockets": [{"node": n, "slot": f"Jewel {n}", "allocated": n < 3, "fits": True,
                             "text": self.jewels.get(n),
                             "item": self.jewels.get(n) and self.jewels[n].splitlines()[1]} for n in (1, 2, 3)]}


@pytest.fixture(autouse=True)
def pob(monkeypatch):
    monkeypatch.setattr(common, "WhatIf", Session)
    monkeypatch.setattr(common, "_open_xml", lambda *_a: _xml({1: BIG, 2: RUBY}))
    monkeypatch.setattr(common, "_safe", lambda fn, **_k: fn())


def test_a_worn_jewel_changes_places_with_the_other_one():
    out = jewels.rank_jewel_sockets("Jewel 1", "Life")
    assert out["base"] == {"Life": 180}  # 50x1 + 10x3
    best, now = out["results"]
    assert (best["slot"], best["swaps_with"], best["gain"]) == ("Jewel 2", "Ruby", 80)  # 50x3 + 10x1
    assert now["now"] and now["gain"] == 0 and "points" not in out


def test_sockets_nearby_come_with_their_path():
    best = jewels.rank_jewel_sockets("Jewel 1", "Life", max_path_cost=3)["results"][0]
    assert (best["slot"], best["allocate"], best["points"]) == ("Jewel 3", [8, 9, 3], 3)
    assert best["path_alone"]["gain"] == 3 and best["gain"] == 203  # +3 passives, 50 at 5 instead of 1
    assert "swaps_with" not in best and "replaces" not in best


def test_a_jewel_that_does_not_fit_the_old_socket_is_left_out(monkeypatch):
    monkeypatch.setattr(jewels, "_fits", lambda *_a: False)
    best = jewels.rank_jewel_sockets("Jewel 1", "Life")["results"][0]
    assert (best["slot"], best["replaces"], best["gain"]) == ("Jewel 2", "Ruby", 70)  # 50x3
    assert "swaps_with" not in best


def test_a_new_jewel_replaces_the_one_there():
    rows = jewels.rank_jewel_sockets(BIG.replace("50", "20"), "Life")["results"]
    assert [(r["slot"], r["replaces"], r["gain"]) for r in rows] == [("Jewel 2", "Ruby", 30), ("Jewel 1", "Big", -30)]


@pytest.mark.parametrize("asked, said", [("Jewel 3", "no jewel in Jewel 3"), ("Ring 1", "Jewel 1 \\(Big\\)"),
                                         ("Rarity: MAGIC\nRing", "not a jewel")])
def test_what_is_not_a_jewel_is_refused(asked, said):
    with pytest.raises(ValueError, match=said):
        jewels.rank_jewel_sockets(asked, "Life")
