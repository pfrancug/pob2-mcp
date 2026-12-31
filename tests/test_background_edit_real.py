"""Edits of a saved build where PoB reads something else than the file has: the edit must be made
to the skill groups and passives the tools show. With the real hidden PoB, on a temporary folder."""

from pathlib import Path

import pytest

from pob2_mcp import background, control, engine, live, undo
from pob2_mcp.tools import build as build_tools

BUILDS = Path(__file__).resolve().parent / "live" / "builds"
Worker = engine.Worker

pytestmark = pytest.mark.skipif(not (control.pob_dir() / "Launch.lua").is_file(), reason="PoB is not installed")


@pytest.fixture
def saved(hidden_pob, monkeypatch, tmp_path_factory):
    """Puts a copy of a reference build into the folder, as S.xml, and returns its path."""
    aside = tmp_path_factory.mktemp("aside")
    monkeypatch.setattr(live, "BACKUP_DIR", aside / "backups")
    monkeypatch.setattr(undo, "UNDO_DIR", aside / "undo")
    worker = Worker(control.pob_dir())
    monkeypatch.setattr(engine, "Worker", lambda _dir: worker)
    hidden_pob.answers["info"] = {"open": True, "file": hidden_pob.file}
    path = hidden_pob.folder / "S.xml"

    def put(name):
        path.write_bytes((BUILDS / f"{name}.xml").read_bytes())
        return path
    try:
        worker.wait_ready(engine.START_SECONDS)
        monkeypatch.setattr(worker, "wait_ready", lambda _seconds: None)  # it says so once
        hidden_pob.version = worker.eval(engine._VERSION)
        hidden_pob.options = worker.eval(engine._OPTIONS)
        yield put
    finally:
        background.close()
        worker.close()


def _edit(*changes):
    answer = build_tools.edit_build(list(changes), build="S")
    assert "error" not in answer, answer
    return answer


def _groups():
    shown = build_tools.get_build(build="S")["skills"]
    active = next(s for s in shown["skill_sets"] if s["active"])
    return [[gem["name"] for gem in group["gems"]] for group in active["groups"]], shown["main_socket_group"]


def test_a_group_is_the_one_the_tools_show_after_items_took_theirs_along(saved):
    saved("support")
    groups, _ = _groups()
    main = next(i for i, gems in enumerate(groups) if "Discipline" in gems)
    _edit({"type": "main_group", "group": main + 1})
    _edit({"type": "remove_item", "slot": "Weapon 1"}, {"type": "remove_item", "slot": "Weapon 2"})
    after, main = _groups()
    assert len(after) < len(groups) and "Discipline" in after[main - 1]
    gone = next(i for i, gems in enumerate(after) if "Blasphemy" in gems)
    _edit({"type": "remove_group", "group": gone + 1})
    left, main = _groups()
    assert left == after[:gone] + after[gone + 1:] and "Discipline" in left[main - 1]


def test_passives_that_lost_their_connection_do_not_come_back(saved):
    saved("bow")
    before = build_tools.get_build(build="S")["passive_nodes"]
    _edit({"type": "deallocate", "nodes": [59881]})
    cut = build_tools.get_build(build="S")["passive_nodes"]
    assert cut < before - 1  # others hung on it
    _edit({"type": "allocate", "nodes": [59881]})
    assert build_tools.get_build(build="S")["passive_nodes"] == cut + 1


def test_custom_sections_of_one_name_all_stay(saved):
    path = saved("bow")
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("</PathOfBuilding2>", '\t<Mine a="1"/>\n\t<Mine a="2"/>\n</PathOfBuilding2>'),
                    encoding="utf-8")
    _edit({"type": "level", "value": 80})
    assert path.read_text(encoding="utf-8").count("<Mine") == 2


def test_an_edit_says_what_it_broke(saved):
    saved("bow")
    fine = _edit({"type": "config", "name": "enemyIsBoss", "value": "None"})
    assert fine["new_problems"] == []
    idle = _edit({"type": "add_gem", "group": 1, "name": "Feeding Frenzy I"})
    assert any("Feeding Frenzy I in group 1 does nothing" in line for line in idle["new_problems"])
    bare = _edit({"type": "remove_item", "slot": "Weapon 1"})
    assert any("Lightning Arrow" in line and "weapon" in line for line in bare["new_problems"])
    assert not any("Feeding Frenzy" in line for line in bare["new_problems"])  # broken before this edit
