"""Which of PoB's numbers reach the tools: minions, each weapon, "no limit" and the sidebar."""

from __future__ import annotations

import math

from pob2_mcp.objective import Objective
from pob2_mcp.pob_calc import PoBGroup, calculate
from pob2_mcp.pob_whatif import WhatIf
from pob2_mcp.tools import common
from pob2_mcp.tools.evaluate import _same
from test_bridge_lua import OPEN_A, _bridge

XML = "<PathOfBuilding2/>"


class FakeBridge:
    def __init__(self, **replies):
        self.replies, self.sent = replies, []

    def request(self, command, timeout=None, **params):
        self.sent.append((command, params))
        return self.replies[command]


def test_pob_sends_minion_and_per_hand_stats_and_null_for_no_limit():
    calc, base = _bridge("""MAIN_OUTPUT = { Life = 100, FireMaximumHitTaken = math.huge, Bad = 0/0,
        MainHand = { AverageHit = 50 }, Minion = { CombinedDPS = 900, Life = 7 }, Other = { X = 1 } }
      """ + OPEN_A + """
      return ask('{"id":1,"cmd":"calc","groups":false,"xml":"<PathOfBuilding2 A        />"}', '{"id":2,"cmd":"ping"}')""")
    assert calc["output"] == {"Life": 100, "FireMaximumHitTaken": None, "MainHand.AverageHit": 50,
                              "Minion.CombinedDPS": 900, "Minion.Life": 7, "MinionDPS": 900}


def test_calculate_reads_null_as_infinite_and_asks_for_group_fields():
    bridge = FakeBridge(calc={"output": {"Life": 5, "FireMaximumHitTaken": None}, "groups": [
        {"index": 1, "output": {"TotalDPS": 0}, "minion": "Wolf", "minion_output": {"TotalDPS": 9, "X": None}}]})
    result = calculate(XML, bridge=bridge, fields=["Minion.Life"])
    assert result.output == {"Life": 5.0, "FireMaximumHitTaken": math.inf}
    assert result.groups[0].minion_output == {"TotalDPS": 9, "X": math.inf}
    assert bridge.sent[0][1]["fields"] == ["Minion.Life"]


def test_whatif_reads_null_as_infinite():
    bridge = FakeBridge(wi_open={"session": "wi1", "base": {"Hit": None}},
                        wi_eval={"results": [{"ok": True, "out": {"Hit": None, "Life": 1}}, {"ok": False, "error": "x"}]})
    wi = WhatIf(XML, bridge=bridge)
    assert wi.base == {"Hit": math.inf}
    assert wi.eval([{}, {}]) == [{"ok": True, "out": {"Hit": math.inf, "Life": 1}}, {"ok": False, "error": "x"}]


def test_default_stats_are_pobs_sidebar_without_empty_side_stats():
    output = {"TotalDPS": 0.0, "AverageDamage": 5.0, "IgniteDPS": 0.0, "BleedDPS": 3.0, "MainHand.AverageHit": 6.0,
              "FireMaximumHitTaken": math.inf, "SomethingElse": 1.0}
    assert common._pick(output, None) == {"TotalDPS": 0.0, "AverageDamage": 5.0, "BleedDPS": 3.0,
                                          "MainHand.AverageHit": 6.0, "FireMaximumHitTaken": math.inf}
    assert common._pick(output, ["MainHand.*", "IgniteDPS"]) == {"MainHand.AverageHit": 6.0, "IgniteDPS": 0.0}
    assert common._pick(output, ["*"]) == output
    assert common._safe(lambda: common._pick(output, ["FireMaximumHitTaken"])) == {"FireMaximumHitTaken": None}


def test_a_minion_skill_shows_its_minions_damage():
    class Result:
        main_group = 1
        groups = [PoBGroup.from_reply({"index": 1, "skill": "Wolf Pack", "output": {"TotalDPS": 0, "MinionDPS": 900},
                                       "minion": "Wolf", "minion_output": {"CombinedDPS": 900, "Junk": 1}}),
                  PoBGroup.from_reply({"index": 2, "skill": "Spark", "output": {"TotalDPS": 10}})]
    wolf, spark = common._skills(Result)
    assert wolf["minion"] == {"name": "Wolf", "stats": {"CombinedDPS": 900}} and "minion" not in spark


def test_before_and_after_lists_side_stats_only_when_they_changed():
    before, after = {"Life": 1, "IgniteDPS": 2, "BleedDPS": 3}, {"Life": 1, "IgniteDPS": 2, "BleedDPS": 4}
    assert set(common._delta(before, after)) == {"Life", "BleedDPS"}
    assert set(common._delta(before, after, keep="IgniteDPS")) == set(before)
    assert set(common._delta(before, after, ["IgniteDPS"])) == set(before)
    assert common._delta({"Hit": math.inf}, {"Hit": math.inf})["Hit"]["change"] == 0


def test_goals_and_checks_cope_with_no_limit():
    hit = Objective.parse(None, {"Hit": 1})
    assert hit.score({"Hit": math.inf}, {"Hit": math.inf}) == 0
    assert hit.score({"Hit": math.inf}, {"Hit": 5}) == math.inf
    assert hit.score({"Hit": 5}, {"Hit": math.inf}) == -math.inf
    limit = Objective.parse("Life", None, [{"stat": "Hit", "at_least": 100}])
    assert not limit.breaks({"Hit": math.inf, "Life": 1}, {"Hit": math.inf, "Life": 1})
    assert _same(math.inf, math.inf) and not _same(5, math.inf) and not _same(math.inf, 5)
