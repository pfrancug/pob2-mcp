"""optimize_build's search on a fake what-if session: a 'calculator' that sums values per
support gem and per item (the real one is PoB's; this only checks the search's decisions).
The session's build is a real fixture build, so exported XML, gem and item reading are real."""

from __future__ import annotations

from pathlib import Path

from pob2_mcp import build_opt, legality, live_edit, live_gems, tree_opt
from pob2_mcp.api import Build
from pob2_mcp.objective import Objective

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "build-002-warrior-titan-leap-slam.xml"
# group 1: Leap Slam + Brambleslam, Fist Of Kalguur, Concussive Runes; group 2 also has Brambleslam
SUPPORT_DPS = {"Brambleslam": 10, "Fist Of Kalguur": 1, "Concussive Runes": 2, "Alpha": 50, "Beta": 30,
               "Gamma": 5, "Delta": -3}
RING = "Rarity: UNIQUE\n{name}\nIron Ring\nItem Level: 80\n+1 to Strength"
ITEM_STATS = {"Glass Band": (100, -500), "Steady Band": (20, 0), "Dull Band": (-5, 0)}


class FakeSession:
    def __init__(self) -> None:
        self.build = Build.loads(FIXTURE.read_text(encoding="utf-8"))
        self.base = self._stats(self.build)
        self.applied = []

    # numbers ---------------------------------------------------------------------
    def _stats(self, build: Build):
        dps, life = 100.0, 1000.0
        group = live_gems.read_skill_groups(build)["groups"][0]
        dps += sum(SUPPORT_DPS.get(g["name"], 0) for g in group["gems"][1:])
        ring = build.items.get_item("Ring 1")
        if ring is not None:
            name = ring.raw_text.strip().splitlines()[1].strip()
            d, l = ITEM_STATS.get(name, (0, 0))
            dps, life = dps + d, life + l
        return {"CombinedDPS": dps, "Life": life}

    def _change(self, build: Build, change):
        for group, slot, gem_id in change.get("gems") or []:
            gem = {"name": gem_id, "gem_id": gem_id}
            if slot > len(live_gems.read_skill_groups(build)["groups"][group - 1]["gems"]):
                live_gems.add_gem(build, group, gem, level=20)
            else:
                live_gems.replace_gem(build, group, slot, gem, level=20)
        if change.get("item"):
            live_edit.set_item(build, change["item"]["slot"], change["item"]["text"])
        return build

    # the WhatIf surface the search uses --------------------------------------------
    @property
    def groups(self):
        out = []
        for g in live_gems.read_skill_groups(self.build)["groups"]:
            out.append({"index": g["index"], "enabled": g["enabled"],
                        "gems": [{"name": x["name"], "support": k > 1} for k, x in enumerate(g["gems"], 1)]})
        return out

    @property
    def points(self):
        return {"normal_used": 0, "normal_max": 0}

    def eval(self, trials):
        return [{"ok": True, "out": self._stats(self._change(Build.loads(self.export()), t))} for t in trials]

    def apply(self, change):
        self._change(self.build, change)
        self.applied.append(change)
        self.base = self._stats(self.build)
        return self.base

    def export(self):
        return self.build.serialize()

    def close(self):
        pass


def make(limits=None, uniques=None, supports=("Alpha", "Beta", "Gamma", "Delta", "Brambleslam")):
    wi = FakeSession()
    objective = Objective.parse("CombinedDPS", None, limits)
    objective.check(wi.base)
    tree = tree_opt.Settings(objective, 0, 0, 4, ["Normal", "Notable", "Keystone"])
    settings = build_opt.Settings(objective, tree, passives=False, gems=True)
    catalog = build_opt.Catalog([{"name": n, "gem_id": n} for n in supports], uniques or {})
    catalog.prepare(wi, objective, wi.base, settings)
    run = build_opt.Run(wi, settings, wi.base, catalog, lambda xml: wi)
    return wi, catalog, run


def test_shortlist_leaves_out_used_and_useless_supports():
    _, catalog, _ = make()
    assert [s["name"] for s in catalog.shortlist[1]] == ["Alpha", "Beta", "Gamma"]
    assert catalog.shortlist[2] == []  # group 2 is measured too, but nothing gains there


def test_support_swaps_replace_the_weakest_and_keep_group_size():
    wi, _, run = make()
    run.run()
    gems = [(s["slot"], s["old"], s["new"]) for s in run.steps]
    assert gems == [(3, "Fist Of Kalguur", "Alpha"), (4, "Concussive Runes", "Beta")]
    group = live_gems.read_skill_groups(wi.build)["groups"][0]
    assert len(group["gems"]) == 4
    change = build_opt.change_list([], run.steps)
    assert change["changes"] == [
        {"type": "replace_gem", "group": 1, "index": 3, "name": "Alpha", "level": 20, "quality": 0},
        {"type": "replace_gem", "group": 1, "index": 4, "name": "Beta", "level": 20, "quality": 0}]


def test_a_support_of_the_same_family_is_only_offered_in_place_of_that_family():
    groups = [{"index": 1, "enabled": True, "gems": [
        {"name": "Slam", "support": False}, {"name": "Rapid I", "support": True, "families": ["Rapid"]},
        {"name": "Heft", "support": True}]}]
    catalog = build_opt.Catalog()
    catalog.shortlist = {1: [{"name": "Rapid II", "gem_id": "r2", "families": ["Rapid"]}]}
    settings = build_opt.Settings(None, None)
    assert [m["slot"] for m in build_opt.gem_moves(groups, catalog, settings)] == [2]


def test_a_swap_pob_flags_is_taken_back_and_reported():
    wi, _, run = make(supports=("Alpha", "Beta"))
    line = "You have too many Alpha lineage support gems allocated. Max allowed is 1."
    run.s.checker = legality.Checker({"warnings": []})
    start, apply = wi.export(), wi.apply

    def flagged(change):
        stats = apply(change)
        wi.flags = {"warnings": [line] if "Alpha" in wi.export() else []}
        return stats

    def reopen(xml):
        wi.build, wi.flags = Build.loads(xml), {"warnings": []}
        return wi
    wi.apply, run.reopen = flagged, reopen
    run.run()
    assert "Alpha" in {t["gem_id"] for t in run.catalog.shortlist[1]} and "Alpha" not in start
    assert [s["new"] for s in run.steps] == ["Beta"]
    assert run.refused[0]["why"] == [line] and run.refused[0]["change"].startswith("support Alpha instead of")


def test_unique_that_breaks_a_limit_is_not_taken():
    rings = {"Ring 1": [{"name": n, "text": RING.format(name=n)} for n in ITEM_STATS]}
    _, catalog, run = make(limits=[{"stat": "Life", "max_drop_percent": 10}], uniques=rings, supports=())
    run.run()
    assert [(s["part"], s["item"]) for s in run.steps] == [("item", "Steady Band / Iron Ring")]
    change = build_opt.change_list([], run.steps)["changes"]
    assert change[0]["type"] == "item" and change[0]["slot"] == "Ring 1"
    assert "Steady Band" in change[0]["text"]
    # without the limit the glass ring wins
    _, _, run = make(uniques=rings, supports=())
    run.run()
    assert run.steps[0]["item"].startswith("Glass Band")


def test_later_runs_do_without_earlier_biggest_swaps_and_same_builds_count_once():
    wi, catalog, first = make()
    first.run()
    banned = build_opt.banned_after([first])
    assert banned == {("gem", "alpha")}
    second = build_opt.Run(FakeSession(), first.s, first.base, catalog, lambda xml: None).run(banned)
    assert "Alpha" not in [s["new"] for s in second.steps]
    assert [s["new"] for s in second.steps][0] == "Beta"
    assert build_opt.banned_after([first, second]) == {("gem", "alpha"), ("gem", "beta")}
    a = {"changes": [{"type": "replace_gem", "group": 1, "index": 3, "name": "Alpha"}], "allocate": [],
         "deallocate": []}
    b = {"changes": [{"type": "replace_gem", "group": 1, "index": 4, "name": "Alpha"}], "allocate": [],
         "deallocate": []}
    assert build_opt.signature(a) == build_opt.signature(b)


def test_verify_drops_last_steps_when_full_calculation_is_worse():
    wi, catalog, run = make()
    run.run()
    objective = Objective.parse("CombinedDPS")
    full_base = {"CombinedDPS": 100.0}

    def full_calc(changes):
        # pretend the full calculation finds Beta harmful
        names = [c["name"] for c in changes if c["type"] == "replace_gem"]
        return {"CombinedDPS": 100.0 + (49 if "Alpha" in names else 0) - (80 if "Beta" in names else 0)}, []
    checked = build_opt.verify_runs([run], [], objective, full_base, full_calc)
    assert len(checked) == 1 and checked[0]["dropped_steps"] == 1
    assert [c["name"] for c in checked[0]["change"]["changes"]] == ["Alpha"]


def test_change_list_last_step_per_slot_wins_and_tree_comes_first():
    steps = [{"part": "passive", "allocate": [5], "deallocate": [], "attributes": {}},
             {"part": "gem", "group": 1, "slot": 2, "new": "A", "level": 20, "quality": 0},
             {"part": "gem", "group": 1, "slot": 2, "new": "B", "level": 19, "quality": 0},
             {"part": "item", "slot": "Amulet", "text": "one"},
             {"part": "item", "slot": "Amulet", "text": "two"}]
    change = build_opt.change_list([1], steps)
    assert change["changes"] == [
        {"type": "allocate", "nodes": [5]},
        {"type": "replace_gem", "group": 1, "index": 2, "name": "B", "level": 19, "quality": 0},
        {"type": "item", "slot": "Amulet", "text": "two"}]
    assert change["points"] == 1


def make_items(spares=(), crafts=None, limits=None):
    wi = FakeSession()
    objective = Objective.parse("CombinedDPS", None, limits)
    objective.check(wi.base)
    tree = tree_opt.Settings(objective, 0, 0, 4, ["Normal", "Notable", "Keystone"])
    settings = build_opt.Settings(objective, tree, passives=False, gems=False)
    catalog = build_opt.Catalog(spares=spares, crafts=crafts)
    catalog.prepare(wi, objective, wi.base, settings)
    run = build_opt.Run(wi, settings, wi.base, catalog, lambda xml: wi)
    return wi, catalog, run


def test_spare_is_worn_by_id_once_and_crafts_on_its_slot_stop():
    spares = [{"id": 41, "name": "Steady Band", "slots": ["Ring 1", "Ring 2"], "text": RING.format(name="Steady Band")}]
    # a 'craft' on Ring 1 built from the old ring: worth less than the spare here
    crafts = {"Ring 1": [{"id": "Dull", "mod": "+1 to Dexterity", "group": "Dex", "affix": "Suffix",
                          "text": RING.format(name="Dull Band")}]}
    _, catalog, run = make_items(spares, crafts)
    assert catalog.measured["spares"] == 2 and catalog.measured["crafts"] == 1
    run.run()
    assert [(s["kind"], s["slot"]) for s in run.steps] == [("spare", "Ring 1")]
    assert run.worn_spares == {"41"} and run.changed_slots == {"Ring 1"}
    change = build_opt.change_list([], run.steps)["changes"]
    assert change == [{"type": "equip", "slot": "Ring 1", "item_id": "41"}]
    assert build_opt.what(run.steps[0]) == ("spare", "41")
    # a craft move is not offered once its slot changed
    assert all(m["kind"] != "craft" for m in run._free_moves())


def test_craft_step_keeps_mod_and_text():
    crafts = {"Ring 1": [{"id": "Glass", "mod": "+100 damage", "group": "G", "affix": "Prefix",
                          "text": RING.format(name="Steady Band")}]}
    _, _, run = make_items(crafts=crafts)
    run.run()
    step = run.steps[0]
    assert (step["kind"], step["mod"], step["affix"]) == ("craft", "+100 damage", "Prefix")
    change = build_opt.change_list([], run.steps)["changes"][0]
    assert change["type"] == "item" and "Steady Band" in change["text"]
    assert build_opt.signature({"changes": [change], "allocate": [], "deallocate": []})


def test_equip_keeps_the_replaced_item_stored():
    build = Build.loads(FIXTURE.read_text(encoding="utf-8"))
    old = build.items.get_item("Ring 1")
    spare = build.items.add_item(RING.format(name="Steady Band"))
    before = len(build.items.items())
    live_edit.equip_item(build, "Ring 1", spare.id)
    assert build.items.get_item("Ring 1").id == spare.id
    assert len(build.items.items()) == before
    if old is not None:
        assert build.items.get_item_by_id(old.id) is not None
