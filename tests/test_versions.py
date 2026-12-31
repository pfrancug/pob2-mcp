"""Comparing two PoB versions: the Lua comparison (in PoB's LuaJIT), the version store,
the wording, and the two tools with a stand-in for the running PoB."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import MINIMAL_XML
from pob2_mcp import control, pob_versions
from pob2_mcp.tools import common, versions
from test_lookup_lua import DLL, _run_lua

VERSIONS_LUA = Path(__file__).resolve().parents[1] / "lua" / "versions.lua"

GEMS = """return {{
  ["Gem/Bolt"] = {{ name = "Bolt", grantedEffectId = "BoltPlayer", tagString = "{tags}" }},
  ["Gem/Pet"] = {{ name = "Pet", grantedEffectId = "PetPlayer" }},
  {extra}
}}"""
SKILLS = """return function(skills, mod, flag, skill)
skills["BoltPlayer"] = {{
  name = "Bolt", icon = "{icon}", skillTypes = {{ [SkillType.Spell] = true }},
  levels = {{ [19] = {{ critChance = {crit} }}, [20] = {{ critChance = {crit} }}, [21] = {{ critChance = 9 }} }},
  preDamageFunc = function(activeSkill, output)
    output.x = {code}
  end,
  statSets = {{ {{ label = "Bolt", baseFlags = {{ spell = true{flag} }},
    constantStats = {{ {{ "bolt_radius", {radius} }} }},
    stats = {{ {stats} }},
    levels = {{ [20] = {{ {values}, actorLevel = 90 }} }} }} }},
}}
skills["PetPlayer"] = {{ name = "Pet", minionList = {{ "RaisedPet" }}, statSets = {{ }} }}
skills["Granted"] = {{ name = "Thunderclap", castTime = {crit}, statSets = {{ }} }}
end"""
STAT_MAP = """return function(mod, flag, skill) return {{
  ["bolt_radius"] = {{ mod("Area", "BASE", nil, 0, bit.bor(KeywordFlag.Hit, KeywordFlag.Spell)){div} }},
}} end"""
MINIONS = """return function(mod, flag) local minions = {{}}
minions["RaisedPet"] = {{ name = "Raised Pet", life = {life}, skillList = {{}} }}
return minions end"""
UNIQUE_OLD = "return { [[\nOld Hat\nCap\nVariant: Pre 1.0\nVariant: Current\n{variant:1}+1 to Life\n" \
             "{tags:life}{variant:2}+(5-8) to Life\n]] }"
UNIQUE_NEW = "return { [[\nOld Hat\nCap\nVersion: Pre 1.0\nVersion: Current\n{version:1}+1 to Life\n" \
             "{tags:x}{version:2}+(%s) to Life\n]] }"
TREE = """return {{ nodes = {{
  [10] = {{ skill = 10, name = "Quick", stats = {{ "{stat}" }}, connections = {{ {{ id = 11 }} }} }},
  [11] = {{ skill = 11, name = "Slow", stats = {{ "a\\nb" }} }},
}} }}"""


def make_pob(root: Path, version: str, *, new: bool) -> Path:
    """A folder with the few data files the comparison needs."""
    files = {
        "manifest.xml": f'<PoBVersion>\n\t<Version branch="master" number="{version}"/>\n</PoBVersion>\n',
        "changelog.txt": "VERSION[0.27.0][2026/12/20]\n\n--- Fixed Calculations ---\n* Fix Bolt (someone, other)\n"
                         "VERSION[0.26.0][2026/12/14]\n--- Fixed Calculations ---\n* Older fix (someone)\n",
        "Data/Gems.lua": GEMS.format(tags="Spell, Area" if new else "Spell",
                                     extra='["Gem/New"] = { name = "Newcomer" },' if new else ""),
        "Data/Skills/act_int.lua": SKILLS.format(
            icon="b" if new else "a", crit=12 if new else 10, code="2" if new else "1",
            flag=", area = true" if new else "", radius=20,
            # the same stats in another order: only the damage differs
            stats='"max_damage", "min_damage"' if new else '"min_damage", "max_damage"',
            values="60, 40" if new else "40, 50"),
        "Data/SkillStatMap.lua": STAT_MAP.format(div=", div = 10" if new else ""),
        "Data/Minions.lua": MINIONS.format(life=2 if new else 1),
        "Data/Spectres.lua": "return function() return {} end",
        "Data/Uniques/helmet.lua": UNIQUE_NEW % "6-9" if new else UNIQUE_OLD,
        "Data/Uniques/belt.lua": UNIQUE_NEW % "5-8" if new else UNIQUE_OLD,
        "TreeData/1_0/tree.lua": TREE.format(stat="8% increased Speed" if new else "10% increased Speed"),
        "Modules/CalcOffence.lua": "-- new" if new else "-- old",
        "Modules/Main.lua": f"-- {version}",
    }
    files["Data/Uniques/belt.lua"] = files["Data/Uniques/belt.lua"].replace("Old Hat", "Same Belt")
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def lua_diff(old: Path, new: Path, tree: str = "1_0") -> dict:
    """Run lua/versions.lua on two folders, with PoB's JSON library."""
    def listing(root: Path) -> str:
        files = pob_versions._data_files(root) + [f"TreeData/{tree}/tree.lua"]
        return "{" + ",".join(json.dumps(f) for f in files) + "}"
    out = _run_lua(
        f'package.path = "{(DLL.parent / "lua").as_posix()}/?.lua"\n'
        'local handlers, shared = {}, { jobs = {}, yieldIfDue = function() end }\n'
        f'dofile("{VERSIONS_LUA.as_posix()}")(handlers, shared)\n'
        f'return require("dkjson").encode(shared.jobs.ver_diff({{ old = "{old.as_posix()}/", new = "{new.as_posix()}/",'
        f' tree = "{tree}", files = {{ old = {listing(old)}, new = {listing(new)} }} }}))')
    return json.loads(out)


@pytest.fixture()
def pobs(tmp_path):
    return (make_pob(tmp_path / "old", "0.26.0", new=False), make_pob(tmp_path / "new", "0.27.0", new=True))


def fields(entry: dict) -> dict:
    return {row["field"]: row for row in entry["fields"]}


def test_lua_finds_what_changed_and_nothing_else(pobs):
    result = lua_diff(*pobs)
    assert not result["unreadable"]["old"] and not result["unreadable"]["new"]
    kinds = result["kinds"]
    gems = {e["name"]: e for e in kinds["gems"]["changed"]}
    bolt = fields(gems["Bolt"])
    assert bolt["critChance"] == {"field": "critChance", "old": "10", "new": "12", "level": 20, "levels": 2}
    assert bolt["max_damage"]["old"] == "50" and bolt["max_damage"]["new"] == "60"
    assert "min_damage" not in bolt and "icon" not in bolt  # only its position changed
    assert bolt["baseFlags"]["added"] == ["area"]
    assert bolt["how PoB reads bolt_radius"]["code"] == "changed"
    assert bolt["preDamageFunc"]["code"] == "changed"
    assert fields(gems["Pet"])["Raised Pet: life"]["new"] == "2"
    assert [e["name"] for e in kinds["gems"]["added"]] == ["Newcomer"]
    assert [e["name"] for e in kinds["other_skills"]["changed"]] == ["Thunderclap"]
    # renamed version tags and older rolls are not a change; the current roll is
    assert [e["name"] for e in kinds["uniques"]["changed"]] == ["Old Hat"]
    assert fields(kinds["uniques"]["changed"][0])["text"]["added"] == ["+(6-9) to Life"]
    assert [(e["id"], e["name"]) for e in kinds["passives"]["changed"]] == [("10", "Quick")]


def test_lua_reports_no_change_for_the_same_folder_and_names_a_broken_file(pobs):
    old, _ = pobs
    for found in lua_diff(old, old)["kinds"].values():
        assert not (found["added"] or found["removed"] or found["changed"])
    (old / "Data" / "Minions.lua").write_text("return function() os.exit() end", encoding="utf-8")
    assert lua_diff(old, old)["unreadable"]["old"] == ["Data/Minions.lua"]


# --- the store -----------------------------------------------------------------


@pytest.fixture()
def installed(pobs, tmp_path, monkeypatch):
    """0.26.0 was kept, then PoB updated to 0.27.0."""
    monkeypatch.setattr(control, "STATE_DIR", tmp_path / "state")
    old, new = pobs
    assert pob_versions.keep(old) == "0.26.0"
    monkeypatch.setenv("POB_DIR", str(new))
    return new


def test_versions_are_kept_once_and_opened_again(installed, pobs):
    assert pob_versions.keep() == "0.27.0"
    assert pob_versions.kept() == ["0.26.0", "0.27.0"]
    assert pob_versions.previous("0.27.0") == "0.26.0" and pob_versions.previous("0.26.0") is None
    with pob_versions.source("0.26.0") as a, pob_versions.source("installed") as b:
        assert a.root != b.root and b.installed and not a.installed
        assert (a.root / "Data" / "Gems.lua").read_text() == (pobs[0] / "Data" / "Gems.lua").read_text()
        assert pob_versions.common_tree(a, b) == "1_0"
        assert pob_versions.changed_files(a, b)["calculation"] == ["Modules/CalcOffence.lua"]
        root = a.root
    assert not root.exists()
    with pob_versions.source(str(pobs[0])) as folder:
        assert folder.version == "0.26.0"
    with pytest.raises(ValueError, match="kept versions: 0.26.0, 0.27.0"):
        with pob_versions.source("0.25.0"):
            pass


def test_versions_sort_by_number(tmp_path, monkeypatch):
    monkeypatch.setattr(control, "STATE_DIR", tmp_path)
    (tmp_path / "pob-versions").mkdir()
    for name in ("0.9.0", "0.27.0", "0.10.1"):
        (tmp_path / "pob-versions" / f"{name}.zip").write_bytes(b"")
    assert pob_versions.kept() == ["0.9.0", "0.10.1", "0.27.0"]


def test_changelog_has_only_the_versions_in_between(pobs):
    text = (pobs[1] / "changelog.txt").read_text()
    assert pob_versions.changelog_between(text, "0.26.0", "0.27.0") == [
        {"version": "0.27.0", "date": "2026/12/20", "Fixed Calculations": ["Fix Bolt"]}]


def test_inject_keeps_the_version(pobs, tmp_path, monkeypatch):
    kept = []
    monkeypatch.setattr(pob_versions, "keep", lambda directory: kept.append(directory))
    control._keep_version(pobs[0])
    assert kept == [pobs[0]]

    def fail(directory):
        raise OSError("disk full")
    monkeypatch.setattr(pob_versions, "keep", fail)
    control._keep_version(pobs[0])  # the hooks must not fail over it


# --- wording and matching --------------------------------------------------------


def changed(name, rows, id_="x", **extra):
    return {"name": name, "id": id_, "fields": rows, "total": len(rows), **extra}


def test_a_change_many_gems_share_is_told_once():
    reading = {"field": "part 1: how PoB reads projectiles", "code": "changed"}
    gems = [changed(f"Gem {i}", [reading], str(i)) for i in range(12)]
    gems.append(changed("Own", [reading, {"field": "critChance", "old": "5", "new": "6"}], "own"))
    kinds = {"gems": {"added": [], "removed": [], "changed": gems}}
    (shared,) = pob_versions.shared_changes(kinds).values()
    assert shared == {"change": "PoB counts 'projectiles' in another way", "gems": 13}
    summary = pob_versions.summarise(kinds)["gems"]
    assert summary["changes"] == [{"name": "Own", "id": "own", "changes": ["critChance: 5 -> 6"]}]
    assert summary["only_labels_or_shared_changes"] == 12
    assert pob_versions.summarise(kinds, search="gem 3")["gems"]["changed"] == 1


def test_what_a_build_uses():
    xml = MINIMAL_XML.replace('<Skills activeSkillSet="1"/>', (
        '<Skills activeSkillSet="1"><SkillSet id="1"><Skill enabled="true">'
        '<Gem nameSpec="Bolt" gemId="Gem/Bolt" enabled="true" skillMinion="Ghost"/>'
        '<Gem nameSpec="Off" gemId="Gem/Off" enabled="false"/></Skill></SkillSet></Skills>')).replace(
        '<Tree activeSpec="1"/>', '<Tree activeSpec="1"><Spec treeVersion="1_0" nodes="10,12"/></Tree>').replace(
        '<Items activeItemSet="1" showStatDifferences="true" weaponSet="1"/>', (
            '<Items activeItemSet="1"><Item id="1">\nRarity: UNIQUE\nOld Hat\nCap\nRune: Big Rune\nImplicits: 1\n'
            'Grants Skill: Level 12 Thunderclap\n+7 to Life\n</Item>'
            '<ItemSet id="1"><Slot name="Helmet" itemId="1"/></ItemSet></Items>'))
    row = [{"field": "life", "old": "1", "new": "2"}]

    def kind(*entries, removed=()):
        return {"added": [], "removed": list(removed), "changed": list(entries)}
    kinds = {
        "gems": kind(changed("Bolt", row, "Gem/Bolt"), changed("Off", row, "Gem/Off")),
        "spectres": kind(changed("Ghost", row, "Ghost")),
        "uniques": kind(changed("Old Hat", row, "Old Hat, Cap")),
        "runes": kind(removed=[{"id": "Big Rune", "name": "Big Rune"}]),
        "other_skills": kind(changed("Thunderclap", row, "Granted")),
        "bases": kind(changed("Cap", row, "Base/Cap")),
        "passives": kind(changed("Quick", row, "10"), changed("Slow", row, "11")),
    }
    used = {(u["kind"], u["name"]): u for u in pob_versions.uses(xml, kinds, "1_0")}
    assert set(used) == {("gems", "Bolt"), ("spectres", "Ghost"), ("uniques", "Old Hat"), ("runes", "Big Rune"),
                         ("other_skills", "Thunderclap"), ("bases", "Cap"), ("passives", "Quick")}
    assert used["runes", "Big Rune"]["gone"] and used["gems", "Bolt"]["changes"] == ["life: 1 -> 2"]
    # another passive tree: its passives were not compared
    assert "passives" not in {u["kind"] for u in pob_versions.uses(xml, kinds, "1_1")}


def test_a_shared_change_in_a_build_is_minor():
    row = {"field": "how PoB reads projectiles", "code": "changed"}
    gems = [changed(f"Gem {i}", [row], f"Gem/{i}") for i in range(11)]
    gems.append(changed("Own", [row, {"field": "critChance", "old": "5", "new": "6"}], "Gem/Own"))
    xml = MINIMAL_XML.replace('<Skills activeSkillSet="1"/>', (
        '<Skills activeSkillSet="1"><SkillSet id="1"><Skill enabled="true">'
        '<Gem nameSpec="Gem 1" gemId="Gem/1" enabled="true"/><Gem nameSpec="Own" gemId="Gem/Own" enabled="true"/>'
        '</Skill></SkillSet></Skills>'))
    used = pob_versions.uses(xml, {"gems": {"added": [], "removed": [], "changed": gems}}, None)
    assert [(u["name"], u.get("minor")) for u in used] == [("Own", None), ("Gem 1", True)]


def test_passive_choices_of_other_classes_do_not_concern_a_build():
    xml = MINIMAL_XML.replace(
        '<Tree activeSpec="1"/>', '<Tree activeSpec="1"><Spec treeVersion="1_0" nodes="1,2,3,4,5"/></Tree>')

    def option(id_, **change):
        return changed("Small", [{"field": "options", **change}], id_)
    kinds = {"passives": {"added": [], "removed": [], "changed": [
        option("1", removed=["Mercenary: Speed (3%)"]), option("2", added=["Damage (5%)"]),
        option("3", removed=["Ranger: Speed (3%)"]), option("4", removed=["Ranger: Speed (3%)"]),
        option("5", removed=["Dexterity (+5)"], added=["Damage (5%)"])]}}
    assert [(u["changes"], u.get("records")) for u in pob_versions.uses(xml, kinds, "1_0")] == [
        (["options: without Ranger: Speed (3%)"], 2), (["options: without Dexterity (+5)"], None)]


def test_number_changes_ignore_noise_and_keep_no_limit():
    old = {"stats": {"Life": 100.0, "Mana": 50.0, "Max": float("inf")},
           "skills": [{"group": 1, "skill": "Bolt", "stats": {"TotalDPS": 10.0}}]}
    new = {"stats": {"Life": 110.0, "Mana": 50.0 + 1e-9, "Max": 5.0},
           "skills": [{"group": 1, "skill": "Bolt", "stats": {"TotalDPS": 10.0}}]}
    assert pob_versions.number_changes(old, new) == {
        "stats": {"Life": {"old": 100.0, "new": 110.0, "change_percent": 10.0},
                  "Max": {"old": float("inf"), "new": 5.0}}}


def test_a_skill_is_compared_with_itself_when_groups_come_and_go():
    def skills(*rows):
        return {"stats": {}, "skills": [{"group": i, "skill": n, "stats": {"TotalDPS": d}} for i, (n, d) in enumerate(rows, 1)]}
    old = skills(("Bolt", 10.0), ("Arc", 20.0), ("Spark", 30.0))
    new = skills(("Mace Strike", 5.0), ("Bolt", 10.0), ("Arc", 25.0), ("Spark", 30.0))
    said = pob_versions.number_changes(old, new)
    assert said["skills_added"] == [{"group": 1, "skill": "Mace Strike"}] and len(said["skills"]) == 1
    assert said["skills"][0]["skill"] == "Arc" and said["skills"][0]["group"] == 2
    assert pob_versions.number_changes(new, old)["skills_gone"] == [{"group": 1, "skill": "Mace Strike"}]


def test_a_stat_that_was_zero_and_is_now_left_out_is_no_change():
    old = {"stats": {"ManaCost": 0.0, "Life": 5.0}, "skills": []}
    new = {"stats": {"Life": 5.0, "LifeCost": 0.0}, "skills": []}
    assert not pob_versions.number_changes(old, new)
    assert pob_versions.number_changes({"stats": {"ManaCost": 3.0}, "skills": []}, new)


# --- the tools -------------------------------------------------------------------


class _Result:
    def __init__(self, life):
        self.output, self.groups, self.main_group = {"Life": life}, [], 1


@pytest.fixture()
def running(installed, tmp_path, monkeypatch):
    """A running PoB: the build folder, the comparison, and a calculation that gives `life`."""
    root = tmp_path / "Builds"
    (root / "guides").mkdir(parents=True)
    (root / "a.xml").write_text(MINIMAL_XML, encoding="utf-8")
    (root / "guides" / "b.xml").write_text(MINIMAL_XML.replace('level="90"', 'level="80"'), encoding="utf-8")
    state = {"life": 100.0, "calculated": 0, "root": root}

    def request(command, timeout=20.0, **params):
        if command == "lib_list":
            folder = params.get("folder") or ""
            return {"root": f"{root}/", "entries": [
                {"kind": "build", "path": p.relative_to(root).as_posix()} for p in sorted((root / folder).rglob("*.xml"))]}
        assert command == "ver_diff"
        return lua_diff(Path(params["old"]), Path(params["new"]), params["tree"])

    class NoBridge:
        def __init__(self, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def calculate(xml, bridge=None):
        state["calculated"] += 1
        return _Result(state["life"])
    monkeypatch.setattr(common, "_request", request)
    monkeypatch.setattr(common, "calculate", calculate)
    monkeypatch.setattr(common, "Bridge", NoBridge)
    return state


def test_builds_are_compared_by_their_stored_numbers(running, installed, pobs, monkeypatch):
    monkeypatch.setenv("POB_DIR", str(pobs[0]))
    assert versions.remember_builds(paths=["a"])["stored"] == ["a.xml"]
    assert versions.remember_builds(paths=["a"])["already_stored"] == 1
    monkeypatch.setenv("POB_DIR", str(installed))  # PoB updates
    running["life"] = 120.0
    # an edit after it was stored does not matter: the stored copy is measured again
    (running["root"] / "a.xml").write_text(MINIMAL_XML.replace('level="90"', 'level="91"'), encoding="utf-8")
    before = {p: p.read_bytes() for p in running["root"].rglob("*.xml")}
    result = versions.compare_pob_versions()
    assert (result["old"], result["new"]) == ("0.26.0", "0.27.0")
    assert result["calculation_code_changed"] == ["Modules/CalcOffence.lua"]
    assert result["data"]["gems"]["new"] == ["Newcomer"]
    builds = result["builds"]
    assert builds["changed"][0]["build"] == "a.xml"
    assert builds["changed"][0]["stats"]["Life"]["change_percent"] == 20.0
    assert builds["uses_nothing_changed"] == ["guides/b.xml"] and "remember_builds" in builds["note"]
    measured = running["calculated"]
    assert versions.compare_pob_versions()["builds"]["numbers_changed"] == 1
    assert running["calculated"] == measured  # the new numbers are stored too
    assert {p: p.read_bytes() for p in running["root"].rglob("*.xml")} == before


def test_a_call_that_runs_out_of_time_says_how_many_are_left(running, monkeypatch):
    monkeypatch.setattr(versions, "BUDGET", -1.0)
    result = versions.remember_builds()
    assert result["remaining"] == 2 and result["stored"] == []


def test_plain_reasons(running, tmp_path, monkeypatch):
    assert "kind must be one of" in versions.compare_pob_versions(kind="hats")["error"]
    assert "is not kept" in versions.compare_pob_versions(old="0.1.0")["error"]
    (tmp_path / "state" / "pob-versions" / "0.26.0.zip").unlink()
    assert "no older Path of Building version is kept" in versions.compare_pob_versions()["error"]
