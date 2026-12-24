"""Tools that had no test: item bases, class changes, notes and unsetting a config option."""

from __future__ import annotations

import pytest

from pob2_mcp.api import Build
from pob2_mcp.live_edit import config_inputs, set_config
from pob2_mcp.tools import common, game_data, sets

BUILD = ('<PathOfBuilding2><Build level="90" className="Ranger" ascendClassName="None"/>'
         '<Notes>\nold\n</Notes><Items activeItemSet="1"><ItemSet id="1" weaponSet="2"/></Items>'
         '<Config activeConfigSet="1"><ConfigSet id="1"><Input name="enemyLevel" number="84"/></ConfigSet></Config>'
         '</PathOfBuilding2>')


@pytest.fixture
def asked(monkeypatch):
    calls = []

    def request(command, timeout=20.0, **params):
        calls.append((command, params))
        return {"bases": []}

    monkeypatch.setattr(common, "_request", request)
    return calls


def test_find_bases_asks_pob_with_the_filters_given(asked):
    game_data.find_bases(query="bow")
    assert asked[0][0] == "look_bases" and asked[0][1]["query"] == "bow"


def test_get_notes_reads_the_open_build(monkeypatch):
    monkeypatch.setattr(common, "_open_xml", lambda expected_build="": BUILD)
    assert "old" in sets.get_notes()["notes"]


def test_change_class_needs_something_to_change(monkeypatch):
    monkeypatch.setattr(common, "_guard", lambda: None)
    assert "error" in sets.change_class()


def test_a_config_option_goes_back_to_pobs_own_value():
    build = Build.loads(BUILD)
    assert set_config(build, "enemyLevel", None) == {"field": "config.enemyLevel", "old": 84, "new": None}
    assert "enemyLevel" not in config_inputs(build)


def test_the_active_weapon_set_is_the_item_sets():
    assert Build.loads(BUILD).items.active_weapon_set() == 2
