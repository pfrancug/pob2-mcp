"""The tools for PoB's remaining tabs: argument passing (no PoB needed)."""

from __future__ import annotations

import pytest

from pob2_mcp.tools import checks as checks_tools, common, compare as compare_tools, game_data


@pytest.fixture
def sent(monkeypatch):
    calls = []

    def fake_request(command, timeout=20.0, **params):
        calls.append((command, params))
        return {"total": 0}

    monkeypatch.setattr(common, "_request", fake_request)
    return calls


def test_crafting_and_boss_lookups_send_only_given_arguments(sent):
    game_data.find_crafting("life", item_type="ring")
    game_data.find_boss_skills(tier="uber")
    assert sent == [("look_crafting", {"query": "life", "item_type": "ring", "limit": 20}),
                    ("look_bosses", {"query": "", "tier": "uber", "limit": 10})]


def test_compare_power_sends_the_other_builds_xml(sent, monkeypatch):
    monkeypatch.setattr(common, "_library_file", lambda path: f"<xml {path}>")
    answer = compare_tools.compare_power("guide.xml", stat="Life", categories=["items"])
    assert sent == [("power_report", {"xml": "<xml guide.xml>", "stat": "Life", "categories": ["items"],
                                      "limit": 30, "offset": 0})]
    assert answer["source"] == "Path of Building" and answer["other"] == "guide.xml"


def test_explain_stat_says_when_the_bridge_ignores_buff_mode(sent):
    assert "pob_restart" in checks_tools.explain_stat("Life", buff_mode="unbuffed")["error"]
    assert sent[0][1]["buff_mode"] == "unbuffed"
