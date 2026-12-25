"""``rank_timeless`` in the hidden PoB, against a stand-in tree (``hidden_pob`` in conftest.py)."""

from __future__ import annotations

import pytest

from pob2_mcp.tools import timeless

#: what each notable adds to the stand-in's TotalEHP
WORTH = {"": 0, "good": 30, "fair": 10, "bad": -5}
JEWELS = [{"jewel": "Hate", "name": n, "kind": "abyss", "text": n} for n in ("Ama", "Kur")]
OPTIONS = [{"id": i, "name": i.title(), "stats": [i]} for i in ("bad", "fair", "good")]
OPTIONS[0]["not_read"] = ["bad"]


@pytest.fixture
def pob(hidden_pob):
    state = {"jewel": None, "keystones": {}, "applied": []}
    sockets = [{"node": 7, "slot": "Jewel 7", "allocated": True, "item": "Old Jewel", "timeless": False},
               {"node": 8, "slot": "Jewel 8", "allocated": False, "timeless": False}]

    def ehp(passives=None):
        kept = 40 if passives is None else 0  # the notables as they are
        return {"TotalEHP": 100.0 + kept - 40 + sum(WORTH[v] for v in (passives or {}).values()), "Life": 10}

    def opened(_params):
        state["jewel"] = None
        return {"session": "1", "base": ehp(), "trial_keys": state.get("keys", ["passives"]), "flags": {"warnings": []}}

    def apply(params):
        change = params["change"]
        state["applied"].append(change)
        if "item" in change:
            state["jewel"] = change["item"]["text"]
        return {"base": ehp(), "flags": {"warnings": ["Something is wrong"]}}

    def rows(trials):
        return [{"ok": True, "out": ehp(t["passives"])} for t in trials]

    hidden_pob.answers.update({
        "wi_open": opened, "wi_apply": apply,
        "tl_data": lambda p: {"jewels": JEWELS, "outcomes": {"abyss": OPTIONS}, "sockets": sockets},
        "tl_state": lambda p: {"notables": [{"node": 1, "name": "One"}, {"node": 2, "name": "Two"}],
                               "keystones": state["keystones"].get(state["jewel"], []), "small": {}},
        "wi_tree": lambda p: {"reach": [{"id": 8, "path": [5, 8]}],
                              "wanted": [{"nodes": [{"id": n, "path": [5, 8]}]} for n in p.get("nodes") or []]},
        "wi_eval": lambda p: {"results": rows(p["trials"])},
        "wi_check": lambda p: {"results": rows(p["changes"]), "full_base": ehp()}})
    hidden_pob.state, hidden_pob.sockets = state, sockets
    return hidden_pob


def test_names_that_give_the_same_are_one_result_with_the_best_mix(pob):
    out = timeless.rank_timeless()
    assert "error" not in out, out
    row, = out["results"]
    assert row["names"] == ["Ama", "Kur"] and row["replaces"] == "Old Jewel" and row["socket"] == 7
    assert row["with_notables_kept"]["gain"] == 0 and row["if_notables_give_nothing"]["gain"] == -40
    assert row["best_found"]["notables"] == {"One": "Good", "Two": "Good"}
    assert row["best_found"]["gain"] == row["best_found"]["verified"]["gain"] == 20
    assert [(r["notable"], r["adds"]) for r in row["possible_notables"]] == [("Good", 30), ("Fair", 10), ("Bad", -5)]
    assert row["pob_warnings"] == ["Something is wrong"]
    assert out["not_counted_by_pob"] == {"Hate": [{"notable": "Bad", "lines": ["bad"]}]}
    assert "no table" in out["note"] and "wi_eval" not in pob.on_screen
    assert pob.in_hidden.count("wi_open") == pob.in_hidden.count("wi_close")


def test_a_keystone_you_have_tells_names_apart(pob):
    pob.state["keystones"] = {"Kur": [{"node": 3, "was": "Old", "now": "New", "stats": ["x"], "allocated": True}]}
    assert sorted(r["names"][0] for r in timeless.rank_timeless()["results"]) == ["Ama", "Kur"]
    assert [r["names"] for r in timeless.rank_timeless(jewel="kur")["results"]] == [["Kur"]]


def test_a_seen_jewel_is_measured_as_given(pob):
    row, = timeless.rank_timeless(jewel="Kur", outcomes={"one": "fair", "2": "Bad"})["results"]
    assert row["as_seen"]["gain"] == -35 and "not_given" not in row and "best_found" not in row
    row, = timeless.rank_timeless(jewel="Kur", outcomes={"One": "Fair"})["results"]
    assert row["not_given"]["notables"] == ["Two"]


def test_sockets_nearby_and_another_timeless_jewel(pob):
    pob.sockets[0]["timeless"] = True
    rows = timeless.rank_timeless(max_path_cost=2)["results"]
    far = next(r for r in rows if r["socket"] == 8)
    assert far["points"] == 2 and far["allocate"] == [5, 8] and far["also_takes_out"] == ["Old Jewel"]
    assert {"remove_item": "Jewel 7"} in pob.state["applied"] and {"add": [5, 8]} in pob.state["applied"]
    assert timeless.rank_timeless(socket=8)["results"][0]["allocate"] == [5, 8]


@pytest.mark.parametrize("arguments, said", [
    ({"outcomes": {"One": "Good"}}, "needs jewel"),
    ({"jewel": "Nobody"}, "it has: Ama, Kur"),
    ({"jewel": "Kur", "outcomes": {"Three": "Good"}}, "it has: One, Two"),
    ({"jewel": "Kur", "outcomes": {"One": "Best"}}, "it has: Bad, Fair, Good"),
    ({"jewel": "Kur", "outcomes": {"One": "Good"}, "max_path_cost": 2}, "give the socket"),
    ({"socket": 9}, "no jewel socket 9"),
])
def test_refusals(pob, arguments, said):
    assert said in timeless.rank_timeless(**arguments)["error"]


def test_an_older_bridge_and_a_build_without_sockets(pob):
    pob.sockets[0]["allocated"] = False
    assert "no allocated jewel socket" in timeless.rank_timeless()["error"]
    pob.state["keys"] = ["config"]
    assert "newer bridge" in timeless.rank_timeless()["error"]


def test_when_time_runs_out_the_other_sockets_are_named(pob, monkeypatch):
    monkeypatch.setattr(timeless, "SECONDS", -1.0)
    out = timeless.rank_timeless(max_path_cost=2)
    assert out["not_measured"]["sockets"] == [8] and len(out["results"]) == 1
    out = timeless.rank_timeless(limit=1)
    assert len(out["results"][0]["possible_notables"]) == 1
