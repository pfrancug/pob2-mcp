"""The optimisers in the hidden PoB: where their work goes, what happens when it stops on the
way, and that `apply` only touches the build that was measured. The stand-ins for both PoBs are
``hidden_pob`` in conftest.py; the searches run on test_tree_opt's toy tree."""

from __future__ import annotations

import pytest

import test_tree_opt as toy
from pob2_mcp import background, build_opt, engine, live, undo
from pob2_mcp.live import LiveError
from pob2_mcp.tools import build as build_tools, common, optimise

SEARCHES = ["optimize_tree", "optimize_build"]


def _value(changes):
    added = [n for c in changes if c["type"] == "allocate" for n in c["nodes"]]
    return {"CombinedDPS": 1.0 + sum(toy.VALUES[n] for n in added)}


@pytest.fixture
def pob(hidden_pob, monkeypatch, minimal_xml):
    """Both PoBs with the toy tree. `sessions` lists where each what-if session was opened: a
    pool worker, or the PoB of the tool's own bridge."""
    hidden_pob.xml = minimal_xml
    hidden_pob.sessions = []
    hidden_pob.answers.update({"calc": {"output": {"CombinedDPS": 1.0}}, "info": {"open": True}})

    class Session(toy.FakeWhatIf):
        def __init__(self, xml, fields=None, bridge=None):
            super().__init__()
            self.groups, self.full_dps, self.bridge = [], False, bridge
            pooled = isinstance(bridge, engine.Worker)
            hidden_pob.sessions.append("pool" if pooled else bridge.request("wi_open")["by"])

        def close(self):
            pass

    def full_check(_xml, _keys, bridge, _checker, _remarks):
        def check(changes):
            bridge.request("full_check")
            return _value(changes), []
        return check

    monkeypatch.setattr(common, "WhatIf", Session)
    monkeypatch.setattr(engine, "WhatIf", Session)
    monkeypatch.setattr(optimise, "_full_check", full_check)
    return hidden_pob


def _search(name, **kw):
    if name == "optimize_build":
        kw = {"parts": ["passives"], "protect_defences": False, **kw}
    return getattr(optimise, name)(**{"points": 3, "candidates": 1, "keep_requirements": False, **kw})


@pytest.fixture
def edits(monkeypatch):
    """`apply` without an edit: lists what would be put into the open build."""
    seen = []
    monkeypatch.setattr(build_tools, "_edit_live", lambda changes, save=False, expected_build="":
                        seen.append((changes, expected_build)) or {"undo": "x"})
    return seen


# --- where the work goes -----------------------------------------------------------------------
@pytest.mark.parametrize("name", SEARCHES)
def test_pob_on_screen_gives_only_the_snapshot(pob, name):
    answer = _search(name)
    assert "error" not in answer, answer
    assert answer["results"][0]["gain"] > 0
    assert set(pob.on_screen) == {"read", "eval"}
    assert pob.in_hidden.count("full_check") == 1
    assert pob.sessions.count("hidden") == 1 and pob.sessions.count("pool") >= 2  # checked against the hidden one
    assert answer["build"] == "Open" and answer["hidden_copies"] == 2 and "slower_because" not in answer


@pytest.mark.parametrize("name", SEARCHES)
def test_a_saved_build_is_searched_without_opening_it(pob, name, minimal_xml):
    (pob.folder / "Other.xml").write_text(minimal_xml, encoding="utf-8")
    answer = _search(name, build="Other")
    assert "error" not in answer, answer
    assert answer["build"] == "Other.xml" and "read" not in pob.on_screen
    assert pob.workers[0].loaded == ["Other"]


@pytest.mark.parametrize("name", [*SEARCHES, "leveling_plan"])
def test_wrong_arguments_are_refused_before_pob_is_asked(pob, name):
    assert "max_seconds" in getattr(optimise, name)(max_seconds=1)["error"]
    assert pob.on_screen == [] and pob.workers == []


# --- the hidden PoB stops, or cannot start ----------------------------------------------------
@pytest.mark.parametrize("name", SEARCHES)
def test_a_finished_search_is_not_done_again_when_the_hidden_pob_stops(pob, name, monkeypatch):
    begun = []
    module = {"optimize_tree": toy.tree_opt, "optimize_build": build_opt}[name]
    run = module.Run.run
    monkeypatch.setattr(module.Run, "run", lambda self, *a, **k: begun.append(1) or run(self, *a, **k))
    _search(name)
    once, begun[:] = len(begun), []
    pob.dies_at = "full_check"
    pob.on_screen.clear()
    answer = _search(name)
    assert answer["results"] and len(begun) == once
    assert "full_check" in pob.on_screen and "wi_open" not in pob.on_screen
    assert "closed the connection" in answer["slower_because"] and answer["hidden_copies"] == 2


def test_the_time_already_used_counts_when_the_search_starts_again(pob, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(optimise.time, "monotonic", lambda: clock[0])
    pob.dies_at = "wi_open"
    deadlines = []
    settings = toy.tree_opt.Settings

    class Settings(settings):
        def __init__(self, *args, **kw):
            super().__init__(*args, **kw)
            deadlines.append(kw["deadline"])
            clock[0] += 40.0

    monkeypatch.setattr(toy.tree_opt, "Settings", Settings)
    _search("optimize_tree", max_seconds=60)
    assert deadlines[0] == 60.0 and set(deadlines) == {60.0} and pob.sessions[-1] != "hidden"


def test_both_reasons_are_told_when_nothing_hidden_works(pob):
    pob.no_start = "no hidden PoB today"
    answer = _search("optimize_tree")
    assert answer["results"] and answer["hidden_copies"] == 0
    assert answer["slower_because"] == "no hidden PoB today"  # the same reason, once

    work = optimise._Work()
    work.found = type("Found", (), {"searched_with": {"slower_because": "no copies"}})
    told = optimise._finish({"slower_because": "it stopped", "results": []}, work, 0)["slower_because"]
    assert "it stopped" in told and "no copies" in told


def test_only_the_extra_copies_missing_is_told(pob, monkeypatch):
    def start(*_):
        raise LiveError("no copies")
    monkeypatch.setattr(engine.Pool, "start", start)
    answer = _search("optimize_tree")
    assert answer["hidden_copies"] == 0 and answer["slower_because"] == "no copies"
    assert set(pob.sessions) == {"hidden"}


# --- apply ------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", SEARCHES)
def test_apply_puts_the_result_into_the_build_that_was_searched(pob, edits, name):
    answer = _search(name, apply=1)
    assert edits == [(answer["results"][0]["changes"], pob.file)]
    assert answer["applied"] == {"undo": "x", "rank": 1}


@pytest.mark.parametrize("name", SEARCHES)
def test_apply_is_refused_when_the_open_build_was_changed_meanwhile(pob, edits, name, monkeypatch):
    searched = pob.xml
    monkeypatch.setattr(engine.Sessions, "summary",
                        lambda self: setattr(pob, "xml", searched.replace('level="90"', 'level="91"')) or {})
    answer = _search(name, apply=1)
    assert edits == [] and answer["results"]
    assert "was changed" in answer["applied"]["error"] and "Run it again" in answer["applied"]["error"]


def test_apply_is_refused_when_another_build_was_opened_meanwhile(pob, edits, monkeypatch):
    monkeypatch.setattr(engine.Sessions, "summary",
                        lambda self: pob.__dict__.update(name="B", file=str(pob.folder / "B.xml")) or {})
    answer = _search("optimize_tree", apply=1)
    assert edits == [] and answer["results"] and 'the open build is "B"' in answer["applied"]["error"]


def test_looking_around_in_pob_is_not_a_change(minimal_xml):
    work = optimise._Work()
    work.on_screen = minimal_xml.replace("<Calcs/>", '<Calcs><Section collapsed="false" id="Dot"/></Calcs>')
    looked = work.on_screen.replace('viewMode="TREE"', 'viewMode="CALCS"').replace('zoomLevel="5"', 'zoomLevel="1"')
    assert not work.changed(looked.replace('collapsed="false"', 'collapsed="true"'))
    assert work.changed(looked.replace('activeSpec="1"', 'activeSpec="2"'))


@pytest.fixture
def carry(party, monkeypatch, tmp_path_factory, minimal_xml):
    """A saved build whose file `apply` may write; backups and undo steps go to a temporary folder."""
    aside = tmp_path_factory.mktemp("aside")
    monkeypatch.setattr(live, "BACKUP_DIR", aside / "backups")
    monkeypatch.setattr(undo, "UNDO_DIR", aside / "undo")
    monkeypatch.setattr(build_tools, "_edit_live", lambda *a, **k: pytest.fail("not the open build"))
    party.answers["info"] = {"open": True, "file": party.file}
    party.answers["calc"] = lambda p: {"output": {"CombinedDPS": 1.0, "Life": 200.0 if "Haste" in p["xml"] else 100.0},
                                       "level": 90, "class": "Witch"}
    path = party.folder / "Carry.xml"
    path.write_text(minimal_xml, encoding="utf-8")
    return path


@pytest.mark.parametrize("name", SEARCHES)
def test_apply_with_a_saved_build_writes_its_file(carry, name):
    old = carry.read_bytes()
    answer = _search(name, apply=1, build="Carry")
    assert "error" not in answer["applied"], answer["applied"]
    assert answer["applied"]["rank"] == 1 and answer["applied"]["path"] == "Carry.xml"
    assert carry.read_bytes() != old and undo.count_file(carry) == 1
    assert "error" not in build_tools.undo_edit(build="Carry") and carry.read_bytes() == old


def test_apply_leaves_a_file_alone_that_was_changed_meanwhile(carry, monkeypatch, minimal_xml):
    other = minimal_xml.replace('level="90"', 'level="91"')
    monkeypatch.setattr(engine.Sessions, "summary", lambda self: carry.write_text(other, encoding="utf-8") and {})
    answer = _search("optimize_tree", apply=1, build="Carry")
    assert answer["results"] and "was changed" in answer["applied"]["error"]
    assert carry.read_text(encoding="utf-8") == other


def test_apply_to_a_saved_build_that_is_open_is_refused_before_the_search(party, carry):
    party.answers["info"] = {"open": True, "file": str(carry)}
    for answer in (*(_search(name, apply=1, build="Carry") for name in SEARCHES),
                   optimise.party_apply("Support", apply=True, build="Carry")):
        assert "is the build open in Path of Building" in answer["error"]
    assert party.sessions == []


def test_party_apply_writes_a_saved_build(carry):
    old = carry.read_bytes()
    answer = optimise.party_apply("Support", apply=True, build="Carry")
    assert answer["applied"] is True and answer["path"] == "Carry.xml" and answer["stats"]["Life"]["change"] == 100
    assert b"Haste" in carry.read_bytes() and undo.count_file(carry) == 1
    assert "error" not in build_tools.undo_edit(build="Carry") and carry.read_bytes() == old


# --- leveling_plan ----------------------------------------------------------------------------
def test_leveling_plan_works_in_the_hidden_pob_and_keeps_its_time(pob, monkeypatch):
    from pob2_mcp import level_plan

    where, clock = [], [100.0]

    class Own:
        def __init__(self, xml, fields=None, bridge=None, timeout=None):
            self.bridge = bridge or background.current() or common.Bridge()
            where.append(self.bridge.request("wi_open")["by"])
            self.base, self.points = {"CombinedDPS": 1.0}, {}

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

        def links(self):
            return {"level": 90, "nodes": [{"id": 1, "name": "n1", "fixed": False}]}

    deadlines = []

    def make(xml, tree, levels, objective, open_session, check, gems, items, deadline, gear, trials_at):
        deadlines.append(deadline)
        clock[0] += 50.0
        check(level=10)
        return {"order": [], "ascendancy": [], "checkpoints": [], "anchored": [], "ascendancy_left": [],
                "start_level": 1, "trials": 0}

    monkeypatch.setattr(common, "WhatIf", Own)
    monkeypatch.setattr(level_plan, "make", make)
    monkeypatch.setattr(optimise.time, "monotonic", lambda: clock[0])
    answer = optimise.leveling_plan(max_seconds=100)
    assert "error" not in answer, answer
    assert answer["build"] == "Open" and where == ["hidden"] and set(pob.on_screen) == {"read", "eval"}

    pob.dies_at = "lvl_check"
    deadlines.clear()
    answer = optimise.leveling_plan(max_seconds=100)
    assert answer["slower_because"] and where[-1] == "screen"
    assert len(deadlines) == 2 and deadlines[0] == deadlines[1]


# --- party_export, party_apply ----------------------------------------------------------------
SECTIONS = {"sections": [{"name": "Aura", "text": "Haste\n12\n---"}], "buffs": [{"kind": "Aura", "name": "Haste"}],
            "curse_limit": 1}


@pytest.fixture
def party(pob, minimal_xml):
    (pob.folder / "Support.xml").write_text(minimal_xml.replace('level="90"', 'level="80"'), encoding="utf-8")
    asked = []

    def export(params):
        asked.append(params["xml"])
        return SECTIONS
    pob.answers["party_export"] = export
    pob.answers["calc"] = lambda params: {"output": {"Life": 200.0 if "Haste" in params["xml"] else 100.0}}
    pob.answers["code_decode"] = {"xml": minimal_xml.replace('level="90"', 'level="70"')}
    pob.asked = asked
    return pob


def test_party_export_reads_any_build_and_calculates_in_the_hidden_pob(party):
    for ref, level in (("open", 90), ("Support", 80), ("x" * 300, 70)):
        answer = optimise.party_export(ref)
        assert "error" not in answer, answer
        assert answer["build"] == ref and answer["buffs"] == SECTIONS["buffs"]
        assert f'level="{level}"' in party.asked[-1]
    assert party.in_hidden.count("party_export") == 3 and "party_export" not in party.on_screen


def test_party_export_needs_no_open_build_for_a_saved_one(party):
    party.answers["info"] = {"open": False}
    assert "error" not in optimise.party_export("Support")
    assert "read" not in party.on_screen and "party_export" in party.on_screen


def test_party_apply_measures_in_the_hidden_pob_and_changes_nothing(party):
    answer = optimise.party_apply("Support")
    assert "error" not in answer, answer
    assert answer["build"] == "Open" and answer["applied"] is False
    assert answer["stats"]["Life"]["change"] == 100
    assert not {"calc", "party_export", "write"} & set(party.on_screen)


def test_party_apply_on_a_saved_carry_takes_the_open_support_from_the_screen(party, minimal_xml):
    (party.folder / "Carry.xml").write_text(minimal_xml.replace('level="90"', 'level="60"'), encoding="utf-8")
    answer = optimise.party_apply("open", build="Carry")
    assert "error" not in answer, answer
    assert answer["build"] == "Carry.xml" and 'level="90"' in party.asked[-1]


@pytest.fixture
def session(party, monkeypatch):
    """A stand-in for the edit of the open build; lists what was pushed."""
    pushed = []

    class Session:
        def __init__(self, expect=None):
            assert expect == party.file

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

        def read_xml(self):
            return party.xml

        def info(self):
            return type("Info", (), {"file": party.file, "name": party.name})

        def push(self, build, save=False):
            pushed.append((build.to_xml(), save))

    monkeypatch.setattr(optimise, "LiveSession", Session)
    monkeypatch.setattr(common, "_guard", lambda: None)
    monkeypatch.setattr(optimise.undo, "push", lambda *a, **k: 7)
    return pushed


def test_party_apply_writes_the_open_build_once_even_when_the_hidden_pob_stops(party, session):
    party.dies_at = "calc"
    answer = optimise.party_apply("Support", apply=True)
    assert answer["applied"] is True and "step 7" in answer["undo"] and answer["slower_because"]
    assert len(session) == 1 and "Haste" in session[0][0] and session[0][1] is False


def test_party_apply_refuses_a_build_that_was_changed_since(party, session, monkeypatch):
    measured, calc = party.xml, common._calc

    def edited_meanwhile(xml, fields=None, skills=False):
        party.xml = measured.replace('level="90"', 'level="91"')
        return calc(xml, fields, skills)
    monkeypatch.setattr(common, "_calc", edited_meanwhile)
    answer = optimise.party_apply("Support", apply=True)
    assert answer["applied"] is False and "was changed" in answer["error"] and session == []
    assert answer["stats"]["Life"]["change"] == 100
