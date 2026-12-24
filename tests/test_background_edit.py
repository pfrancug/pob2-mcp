"""Edits of a saved build that is not open: what is written, when nothing may be, and undo."""

import json
import re

import pytest

from pob2_mcp import live, undo
from pob2_mcp.live import BridgeCommandError
from pob2_mcp.tools import build as build_tools, changes as changes_tools, common, sets

XML = """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
\t<Build level="92" className="Witch" ascendClassName="Lich" characterLevelAutoMode="false" mainSocketGroup="1">
\t\t<PlayerStat stat="Life" value="1"/>
\t</Build>
\t<Config activeConfigSet="1">
\t\t<ConfigSet id="1" title="Default"/>
\t</Config>
\t<Items activeItemSet="1"><!-- mine > yours --></Items>
\t<Notes>
old &apos;notes&apos;
\t</Notes>
\t<Skills activeSkillSet="1"/>
\t<Tree activeSpec="1">
\t\t<Spec nodes="1,2" classId="1">
\t\t\t<URL>
\t\t\t\tlink of 1,2
\t\t\t</URL>
\t\t</Spec>
\t</Tree>
</PathOfBuilding2>"""
LISTS = {kind: [{"id": 1, "name": "Default", "active": True}] for kind in sets.KINDS}
LEVEL = [{"type": "level", "value": 80}]
#: commands that would change PoB on screen or its files
CHANGES = {"write", "save", "reload", "set_switch", "set_manage", "set_class", "lib_new", "lib_open", "lib_save_as"}


@pytest.fixture
def pob(hidden_pob, monkeypatch, tmp_path_factory):
    aside = tmp_path_factory.mktemp("aside")
    monkeypatch.setattr(live, "BACKUP_DIR", aside / "backups")
    monkeypatch.setattr(undo, "UNDO_DIR", aside / "undo")
    monkeypatch.setattr(common, "_guard", lambda: pytest.fail("the guard is about PoB on screen"))
    hidden_pob.aside = aside
    hidden_pob.path = hidden_pob.folder / "guides" / "S.xml"
    hidden_pob.path.parent.mkdir()
    hidden_pob.path.write_bytes(XML.replace("\n", "\r\n").encode())
    hidden_pob.answers.update({
        "info": {"open": True, "file": hidden_pob.file}, "set_list": LISTS,
        "calc": lambda p: {"output": {"Life": float(re.search(r'level="(\d+)"', p["xml"]).group(1))}, "level": 1,
                           "class": "Witch"}})
    yield hidden_pob
    assert not CHANGES & set(hidden_pob.on_screen)
    assert [p.name for p in hidden_pob.path.parent.iterdir()] == ["S.xml"]  # nothing left beside it


def _backups(pob):
    folder = pob.aside / "backups"
    return [p.read_bytes() for p in sorted(folder.iterdir())] if folder.exists() else []


def _pob_changes(pob, old, new):
    """The hidden PoB changes its own open build when asked."""
    def run(_params):
        held = pob.workers[-1].build
        pob.workers[-1].build = {**held, "xml": held["xml"].replace(old, new)}
        return {"changed": ["items"]}
    return run


def test_an_edit_changes_only_its_place_in_the_file(pob):
    old = pob.path.read_bytes()
    answer = build_tools.edit_build(LEVEL, build="guides/S")
    assert "error" not in answer
    assert pob.path.read_bytes() == old.replace(b'level="92"', b'level="80"')
    assert answer["saved"] is True and answer["path"] == answer["build"] == "guides/S.xml"
    assert answer["stats"]["Life"]["before"] == 92 and answer["stats"]["Life"]["after"] == 80
    assert _backups(pob) == [old] and 'build="guides/S.xml"' in answer["undo"]


def test_undo_gives_the_same_bytes_back(pob):
    states = [pob.path.read_bytes()]
    for level in (80, 70):
        assert "error" not in build_tools.edit_build([{"type": "level", "value": level}], build="guides/S")
        states.append(pob.path.read_bytes())
    answer = build_tools.undo_edit(build="guides/S.xml")
    assert pob.path.read_bytes() == states[1] and answer["steps_left"] == 1 and answer["saved"] is True
    assert answer["stats"]["Life"]["before"] == 70 and answer["stats"]["Life"]["after"] == 80
    build_tools.undo_edit(build="guides/S")
    assert pob.path.read_bytes() == states[0]
    assert "nothing to undo" in build_tools.undo_edit(build="guides/S")["error"]


def test_undo_refuses_a_file_changed_since(pob):
    build_tools.edit_build(LEVEL, build="guides/S")
    pob.path.write_bytes(pob.path.read_bytes() + b"\r\n")
    now = pob.path.read_bytes()
    assert "changed since" in build_tools.undo_edit(build="guides/S")["error"]
    assert pob.path.read_bytes() == now and undo.count_file(pob.path) == 1


def test_steps_of_files_and_of_the_open_build_do_not_mix(pob, monkeypatch):
    undo.push(XML, file=pob.file, name="Open", changes=["open"])
    build_tools.edit_build(LEVEL, build="guides/S")
    assert undo.count() == 1 and undo.peek()["changes"] == ["open"] and undo.count_file(pob.path) == 1
    pushed = []

    class Session:
        def __init__(self, expect=""):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def info(self):
            return type("Info", (), {"file": pob.file, "name": "Open"})()

        def read_xml(self):
            return XML

        def push(self, build, save):
            pushed.append(build.to_xml())
    monkeypatch.setattr(build_tools, "LiveSession", Session)
    monkeypatch.setattr(common, "_guard", lambda: None)
    assert build_tools.undo_edit()["undone"] == ["open"] and pushed == [XML]
    assert undo.count() == 0 and undo.count_file(pob.path) == 1
    assert build_tools.undo_edit() == {"error": "nothing to undo"}


def test_steps_are_limited_for_each_file_and_in_all(pob, monkeypatch, tmp_path):
    monkeypatch.setattr(undo, "KEEP", 3)
    monkeypatch.setattr(undo, "KEEP_FILES", 5)
    undo.push(XML, file=pob.file, name="Open", changes=["open"])
    for name in "abc":
        for n in range(4):
            undo.push_file(tmp_path / name, b"%d" % n, b"x", name=name, changes=[n])
    assert [undo.count_file(tmp_path / name) for name in "abc"] == [0, 2, 3] and undo.count() == 1
    assert undo.peek_file(tmp_path / "c")["changes"] == [3]


def test_a_step_of_an_older_version_still_counts(pob):
    undo.UNDO_DIR.mkdir(parents=True)
    (undo.UNDO_DIR / "1.json").write_text(json.dumps({"file": "a", "name": "a", "changes": [1], "xml": "<x/>"}),
                                          encoding="utf-8")
    assert undo.peek()["xml"] == "<x/>" and undo.count() == 1


@pytest.mark.parametrize("edit", [
    lambda b: build_tools.edit_build(LEVEL, build=b), lambda b: build_tools.set_config({}, build=b),
    lambda b: build_tools.switch_set(items="1", build=b), lambda b: build_tools.undo_edit(build=b),
    lambda b: sets.manage_set("items", "create", name="New", build=b), lambda b: sets.set_notes("x", build=b),
    lambda b: sets.change_class("Monk", build=b),
])
def test_the_file_open_in_pob_is_refused(pob, edit):
    old = pob.path.read_bytes()
    pob.answers["info"] = {"open": True, "file": str(pob.path).replace("\\", "/").upper()}
    answer = edit("guides/S")
    assert "open in Path of Building" in answer["error"] and "leave out build" in answer["error"]
    assert pob.path.read_bytes() == old and not _backups(pob)


def test_a_file_opened_while_the_change_was_measured_is_refused(pob):
    old, seen = pob.path.read_bytes(), []

    def info(_params):
        seen.append(1)
        return {"open": True, "file": pob.file if len(seen) == 1 else str(pob.path)}
    pob.answers["info"] = info
    assert "open in Path of Building" in build_tools.edit_build(LEVEL, build="guides/S")["error"]
    assert pob.path.read_bytes() == old and undo.count_file(pob.path) == 0


def test_a_file_changed_meanwhile_is_not_overwritten(pob):
    other = XML.encode() + b" "
    calc = pob.answers["calc"]

    def meanwhile(params):
        pob.path.write_bytes(other)
        return calc(params)
    pob.answers["calc"] = meanwhile
    assert "changed by something else" in build_tools.edit_build(LEVEL, build="guides/S")["error"]
    assert pob.path.read_bytes() == other and undo.count_file(pob.path) == 0


@pytest.mark.parametrize("trouble", ["off", "no start", "dies", "refused"])
def test_nothing_is_written_without_the_hidden_pob(pob, monkeypatch, trouble):
    old = pob.path.read_bytes()
    if trouble == "off":
        monkeypatch.setenv("POB2_MCP_WORKERS", "0")
    elif trouble == "no start":
        pob.no_start = "too little memory"
    elif trouble == "dies":
        pob.dies_at = "calc"
    else:
        def refuse(_params):
            raise BridgeCommandError("PoB could not load this build")
        pob.answers["calc"] = refuse
    assert build_tools.edit_build(LEVEL, build="guides/S")["error"]
    assert pob.path.read_bytes() == old and not _backups(pob) and "calc" not in pob.on_screen


def test_an_edit_pob_does_not_keep_is_not_written(pob, monkeypatch):
    old = pob.path.read_bytes()
    monkeypatch.setattr(live.LiveSession, "build", lambda self, **kw: build_tools.Build.loads(XML))
    assert "did not survive" in build_tools.edit_build(LEVEL, build="guides/S")["error"]
    assert pob.path.read_bytes() == old


def test_a_failed_write_leaves_the_file_and_no_step(pob, monkeypatch):
    old = pob.path.read_bytes()

    def fail(*_args):
        raise PermissionError("in use")
    monkeypatch.setattr(changes_tools.os, "replace", fail)
    assert "in use" in build_tools.edit_build(LEVEL, build="guides/S")["error"]
    assert pob.path.read_bytes() == old and undo.count_file(pob.path) == 0


def test_expected_build_is_only_for_the_open_build(pob):
    for answer in (build_tools.edit_build(LEVEL, build="guides/S", expected_build="S"),
                   build_tools.undo_edit(build="guides/S", expected_build="S"),
                   sets.set_notes("x", build="guides/S", expected_build="S")):
        assert "expected_build" in answer["error"]


def test_a_set_change_takes_only_the_sections_pob_changed(pob):
    old = pob.path.read_bytes()
    pob.answers["set_switch"] = _pob_changes(pob, 'activeConfigSet="1"', 'activeConfigSet="2"')
    answer = build_tools.switch_set(config="2", build="guides/S")
    assert answer["changed"] == ["items"] and answer["saved"] is True and answer["stats"] == {"Life": 92.0}
    assert pob.path.read_bytes() == old.replace(b'activeConfigSet="1"', b'activeConfigSet="2"')
    assert pob.workers[-1].build["xml"] == pob.path.read_text(encoding="utf-8")  # PoB loaded what was written
    build_tools.undo_edit(build="guides/S")
    assert pob.path.read_bytes() == old


def test_manage_set_and_change_class_write_the_file(pob):
    pob.answers["set_manage"] = _pob_changes(pob, 'title="Default"', 'title="Boss"')
    answer = sets.manage_set("config", "rename", which="Default", name="Boss", build="guides/S")
    assert answer["done"] == "rename config set" and b'title="Boss"' in pob.path.read_bytes()
    change = _pob_changes(pob, 'className="Witch"', 'className="Monk"')
    pob.answers["set_class"] = lambda p: {"before": {}, "after": {}, **change(p)}
    answer = sets.change_class("Monk", build="guides/S")
    assert set(answer["tree"]) == {"before", "after"} and b'className="Monk"' in pob.path.read_bytes()
    assert undo.count_file(pob.path) == 2 and undo.count() == 0


def test_notes_of_a_file(pob):
    old = pob.path.read_bytes()
    answer = sets.set_notes("more <b>\nlines", append=True, build="guides/S")
    assert answer["notes"] == "old 'notes'\nmore <b>\nlines" == sets.get_notes(build="guides/S")["notes"]
    new = pob.path.read_bytes()
    assert new.startswith(old[:old.index(b"<Notes>")]) and new.endswith(old[old.index(b"\t<Skills"):])
    assert new.count(b"\n") == new.count(b"\r\n")


def test_nothing_to_change_writes_nothing(pob):
    old = pob.path.read_bytes()
    answer = build_tools.edit_build([{"type": "level", "value": 92}], build="guides/S")
    assert "not written" in answer["note"] and pob.path.read_bytes() == old
    assert not _backups(pob) and undo.count_file(pob.path) == 0


def test_set_config_asks_about_the_saved_build(pob):
    pob.answers["look_config"] = {"options": [{"var": "conditionMoving", "type": "check"}]}
    answer = build_tools.set_config({"conditionMoving": True}, build="guides/S")
    assert "error" not in answer and b'name="conditionMoving"' in pob.path.read_bytes()
    assert "look_config" in pob.in_hidden and "look_config" not in pob.on_screen


def test_sections_are_found_and_replaced():
    before = XML.replace('activeSkillSet="1"', 'activeSkillSet="1" x="é"')
    after = before.replace('value="1"', 'value="2"').replace('nodes="1,2"', 'nodes="1"')
    assert changes_tools._as_pob_writes(before, before, after) == after
    assert changes_tools._as_pob_writes(before, before, after, only=("Build",)) == before.replace('value="1"', 'value="2"')
    other_order = before.replace('level="92" className="Witch"', 'className="Witch" level="92"')
    assert changes_tools._as_pob_writes(before, before, other_order) == before
    without = re.sub(r"\n\t<Notes>.*</Notes>", "", before, flags=re.DOTALL)
    added = changes_tools._as_pob_writes(without, before, before.replace("old", "new"))
    assert "new &apos;notes" in added and changes_tools._sections(added)


def test_the_trees_link_follows_the_change():
    edited = build_tools.Build.loads(XML)
    edited.deallocate(2)
    after = XML.replace("link of 1,2", "link of 1")
    assert "\t\t\t\tlink of 1\n" in changes_tools._with_tree_link(edited.to_xml(), XML, after)
    assert changes_tools._with_tree_link(XML, XML, XML) is XML


def test_compare_sets_and_get_notes_take_a_build(pob):
    pob.xml = XML
    pob.answers["set_variant"] = {"xml": XML}
    assert sets.compare_sets([{"items": 1}])["build"] == "Open"
    assert sets.compare_sets([{"items": 1}], build="guides/S")["build"] == "guides/S.xml"
    assert "calc" in pob.in_hidden and "calc" not in pob.on_screen
    pob.on_screen.clear()
    assert sets.get_notes()["notes"] == "old 'notes'" and pob.on_screen == ["read"]
