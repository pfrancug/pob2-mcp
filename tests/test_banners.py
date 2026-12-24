"""``banners.py``: the copy of a build whose banners are as strong as in game."""

from __future__ import annotations

import pytest

from pob2_mcp import banners, live_edit
from pob2_mcp.api import Build
from pob2_mcp.live import BridgeCommandError


def _xml(config: str = "") -> str:
    def group(label, *gems):
        level, quality = (20, 20) if label == "planted" else (18, 0)
        inner = "".join(f'<Gem nameSpec="{g}" enabled="true" level="{level}" quality="{quality}"/>' for g in gems)
        return f'<Skill enabled="true" label="{label}">{inner}</Skill>'
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<PathOfBuilding2><Build level="90" className="Warrior" '
            'mainSocketGroup="1"/><Skills activeSkillSet="1"><SkillSet id="1">'
            + group("planted", "War Banner") + group("armour", "Enduring Legacy", "War Banner")
            + f'</SkillSet></Skills><Config activeConfigSet="1"><ConfigSet id="1" title="Default">{config}'
              "</ConfigSet></Config></PathOfBuilding2>")


def _copy(group, legacy_more=None):
    return {"name": "War Banner", "group": group, "legacy": legacy_more is not None, "legacy_more": legacy_more,
            "aura_inc": 54, "aura_more": 1, "magnitude_inc": 75, "magnitude_more": 1}


class _Bridge:
    def __init__(self, planted, copies):
        self.facts = {"planted": planted, "banners": copies}

    def request(self, cmd, timeout=None, **params):
        assert cmd == "banner_facts"
        return self.facts


def _blocks(xml):
    return [("".join(b.itertext()).strip()) for b in
            live_edit.active_config_set(Build.loads(xml)).findall("CustomModifierBlock")]


def test_a_planted_banner_is_weakened_to_the_sum_of_both_increases():
    xml, rows = banners.in_game_copy(_xml(), _Bridge(True, [_copy(1), _copy(2, -52)]))
    assert rows == [{"banner": "War Banner", "counts": "the planted one", "pob_percent": 269.5, "in_game_percent": 229.0}]
    # (1 + 0.54 - 0.23) * 1.75 = 2.29
    assert _blocks(xml) == ["Aura Skills have 23% reduced War Banner Aura Magnitudes"]
    assert xml.count('enabled="false"') == 0


def test_without_planting_only_enduring_legacys_banner_counts():
    source = _xml('<Input name="bannerValour" number="5"/>')
    xml, rows = banners.in_game_copy(source, _Bridge(False, [_copy(1), _copy(2, -52)]))
    assert rows[0]["pob_percent"] == 0 and rows[0]["in_game_percent"] == 109.9
    inputs = live_edit.config_inputs(Build.loads(xml))
    assert inputs["bannerPlanted"] is True and inputs["bannerValour"] == 0
    assert _blocks(xml) == ["Aura Skills have 91% reduced War Banner Aura Magnitudes"]
    first, second = xml.split("<Skill ")[1:3]
    # the gem that is not planted stands in for the other at its level, and keeps its quality (Spirit)
    assert 'level="18"' in first and 'quality="20"' in first and 'level="18"' in second
    assert 'enabled="false"' not in xml


def test_pob_0_28_weakens_enduring_legacys_banner_itself():
    """`banner_facts` then has the weakness in aura_more and nothing left out."""
    weak = {**_copy(2, 0), "aura_more": 0.48}
    xml, rows = banners.in_game_copy(_xml(), _Bridge(False, [_copy(1), weak]))
    assert (rows[0]["pob_percent"], rows[0]["in_game_percent"]) == (0, 109.9)
    # one line for both copies: it has to bring the stronger one, which PoB counts, down to 1.099
    assert _blocks(xml) == ["Aura Skills have 91% reduced War Banner Aura Magnitudes"]
    xml, rows = banners.in_game_copy(_xml(), _Bridge(True, [weak]))
    assert (rows[0]["pob_percent"], rows[0]["in_game_percent"]) == (129.4, 109.9)
    assert _blocks(xml) == ["Aura Skills have 23% reduced War Banner Aura Magnitudes"]
    xml, rows = banners.in_game_copy(_xml(), _Bridge(True, [_copy(1), weak]))
    assert rows[0]["in_game_percent"] == 229 and _blocks(xml) == ["Aura Skills have 23% reduced War Banner Aura Magnitudes"]


def test_a_banner_that_is_neither_planted_nor_in_enduring_legacy_gives_nothing():
    dread = {**_copy(1), "name": "Dread Banner"}
    xml, rows = banners.in_game_copy(_xml(), _Bridge(False, [dread, _copy(2, -52)]))
    assert [r["banner"] for r in rows] == ["War Banner"]
    assert "Aura Skills have 154% reduced Dread Banner Aura Magnitudes" in _blocks(xml)[0]


def test_nothing_to_correct():
    class Refuses:
        def request(self, *args, **kwargs):
            raise AssertionError("no banner, so PoB is not asked")
    assert banners.in_game_copy("<PathOfBuilding2/>", Refuses()) is None
    assert banners.in_game_copy(_xml(), _Bridge(False, [_copy(1)])) is None  # not planted, not in Enduring Legacy
    plain = {**_copy(1), "magnitude_inc": 0}
    assert banners.in_game_copy(_xml(), _Bridge(True, [plain])) is None


def test_an_older_bridge_costs_nothing_but_the_second_calculation():
    class Old:
        def request(self, *args, **kwargs):
            raise BridgeCommandError("unknown cmd: banner_facts")
    with pytest.raises(RuntimeError, match="pob_restart"):
        banners.in_game_copy(_xml(), Old())


def test_custom_modifiers_already_there_are_kept():
    new = '<CustomModifierBlock title="Mine" enabled="true">10% increased Life</CustomModifierBlock>'
    old = '<Input name="customMods" string="10% increased Life"/>'
    for config in (new, old):
        build = Build.loads(_xml(config))
        live_edit.add_custom_mods(build, ["a", "b"])
        assert _blocks(build.to_xml()) == ["10% increased Life", "a\n\tb"]


def test_differences_read_a_missing_stat_as_0():
    assert banners.differences({"Life": 1, "TotalEHP": 5}, {"Life": 1, "TotalEHP": 4, "FireResistOverCap": 6}) == {
        "TotalEHP": {"pob": 5, "in_game": 4}, "FireResistOverCap": {"pob": 0, "in_game": 6}}


def test_tools_show_both_numbers_or_keep_pobs(monkeypatch):
    from types import SimpleNamespace

    from pob2_mcp.tools import common

    class Bridge:
        def __init__(self, timeout=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

    monkeypatch.setattr(common, "Bridge", Bridge)
    monkeypatch.setattr(common, "calculate", lambda xml, **_kw: SimpleNamespace(output={"Life": 100, "TotalEHP": 80}))
    monkeypatch.setattr(common.banners, "in_game_copy", lambda xml, bridge: ("<copy/>", [{"banner": "War Banner"}]))
    out = common._banners_in_game("<x/>", {"Life": 100, "TotalEHP": 90}, ["Life", "TotalEHP"])["banners_in_game"]
    assert out["stats"] == {"TotalEHP": {"pob": 90, "in_game": 80}} and out["strength"] and "differ" in out["why"]
    monkeypatch.setattr(common.banners, "in_game_copy", lambda xml, bridge: None)
    assert common._banners_in_game("<x/>", {}, None) == {}

    def fails(xml, bridge):
        raise RuntimeError("no")
    monkeypatch.setattr(common.banners, "in_game_copy", fails)
    assert "PoB's own" in common._banners_in_game("<x/>", {}, None)["banners_in_game"]["error"]
