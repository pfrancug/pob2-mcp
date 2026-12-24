"""Background mode for the setup and planner tools: the open build's mark, the hidden PoB in
pob_status and around stop, restart, inject and updates, and planner export of a saved build."""

from __future__ import annotations

from pathlib import Path

from pob2_mcp import background, control, updater
from pob2_mcp.tools import common, planner, setup
from test_planner import _planner

BUILD = '<PathOfBuilding2><Build level="1"/></PathOfBuilding2>'


def _saved(pob, rel="Saved.xml"):
    file = pob.folder / rel
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(BUILD, encoding="utf-8")


def _exporter(folder, *names, data=b"{\r\n}"):
    """What the hidden PoB answers to planner_export: it writes nothing and hands back bytes."""
    def answer(params):
        assert params["collect"] is True
        return {"files": [{"path": str(Path(folder) / name), "passives": 1, "bytes": data.hex()} for name in names]}
    return answer


def test_list_builds_marks_the_open_build(monkeypatch):
    entries = [{"kind": "folder", "name": "a", "path": "a/"}, {"kind": "build", "name": "One", "path": "a/One.xml"},
               {"kind": "build", "name": "Two", "path": "Two.xml"}]
    reply = {"root": "C:/Builds/", "entries": entries, "open": "c:\\builds\\A\\One.xml"}
    monkeypatch.setattr(common, "_request", lambda *a, **k: reply)
    answer = setup.list_builds()
    assert [e.get("open") for e in answer["entries"]] == [None, True, None]
    assert answer["open"] == reply["open"]


def test_list_builds_marks_nothing_without_an_open_build(monkeypatch):
    monkeypatch.setattr(common, "_request", lambda *a, **k: {
        "root": "C:/Builds/", "entries": [{"kind": "build", "name": "One", "path": "One.xml"}]})
    answer = setup.list_builds()
    assert "open" not in answer["entries"][0] and "open" not in answer


def test_pob_status_shows_the_hidden_pob_without_starting_it(hidden_pob, monkeypatch):
    monkeypatch.setattr(control, "auto_reinject", lambda: None)
    monkeypatch.setattr(control, "status", lambda: {"bridge_listening": False})
    assert setup.pob_status()["hidden_pob"]["running"] is False and not hidden_pob.workers
    _saved(hidden_pob)
    with background.hidden("Saved"):
        pass
    shown = setup.pob_status()["hidden_pob"]
    assert shown["running"] is True and shown["build"] == "Saved.xml" and shown["memory_mb"] == 321


def test_inject_stop_and_restart_end_the_hidden_pob(monkeypatch):
    seen = []
    monkeypatch.setattr(background, "close", lambda: seen.append("close"))
    for name in ("inject", "stop", "restart"):
        monkeypatch.setattr(control, name, lambda name=name, **kw: seen.append(name) or {})
    setup.pob_inject(), setup.pob_stop(), setup.pob_restart()
    assert seen == ["close", "inject", "close", "stop", "close", "restart"]


def test_relaunch_ends_the_hidden_pob_first(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(background, "close", lambda: seen.append("close"))
    monkeypatch.setattr(updater.subprocess, "Popen", lambda *a, **k: seen.append("start"))
    updater.relaunch(tmp_path / "pob2-mcp.exe")
    assert seen == ["close", "start"]


def test_a_copy_still_in_use_is_left_for_later(monkeypatch, tmp_path):
    exe, old = tmp_path / "pob2-mcp.exe", tmp_path / "pob2-mcp.exe.old"
    old.write_bytes(b"MZ")
    real = Path.unlink

    def unlink(path, *args, **kwargs):
        if path == old:
            raise PermissionError("in use")
        real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    assert updater.cleanup(exe) == 0 and old.exists()
    assert updater._old_path(exe).name == "pob2-mcp.exe.old1"


def test_export_of_the_open_build_stays_on_screen(hidden_pob, monkeypatch):
    monkeypatch.setattr(common, "_guard", lambda: None)
    hidden_pob.answers["planner_export"] = lambda params: {"files": [], "collected": "collect" in params}
    for build in ("", "open"):
        answer = planner.export_planner(build=build)
        assert answer["by"] == "screen" and answer["collected"] is False
    assert not hidden_pob.workers


def test_export_of_a_saved_build_writes_what_the_hidden_pob_made(hidden_pob, monkeypatch, tmp_path):
    monkeypatch.setattr(common, "_guard", lambda: None)
    _saved(hidden_pob)
    out = tmp_path / "planner"  # made by the export, as PoB makes the last folder
    hidden_pob.answers["planner_export"] = _exporter(out, "Saved.build")
    answer = planner.export_planner(folder=str(out), build="Saved")
    assert (out / "Saved.build").read_bytes() == b"{\r\n}"
    assert answer["build"] == "Saved.xml" and answer["files"] == [{"path": str(out / "Saved.build"), "passives": 1}]
    assert "planner_export" not in hidden_pob.on_screen

    again = planner.export_planner(folder=str(out), build="Saved")
    assert "overwrite=true" in again["error"]
    hidden_pob.answers["planner_export"] = _exporter(out, "Saved.build", data=b"new")
    planner.export_planner(folder=str(out), build="Saved", overwrite=True)
    assert (out / "Saved.build").read_bytes() == b"new"


def test_export_makes_no_more_folders_than_pob_and_names_the_failed_loadouts(hidden_pob, monkeypatch, tmp_path):
    monkeypatch.setattr(common, "_guard", lambda: None)
    _saved(hidden_pob)
    hidden_pob.answers["planner_export"] = _exporter(tmp_path / "no" / "such", "a.build")
    single = planner.export_planner(build="Saved")
    assert single == {"error": "PoB could not write the file: Couldn't open the file for writing."}
    assert not (tmp_path / "no").exists()

    (tmp_path / "taken.build").mkdir()
    hidden_pob.answers["planner_export"] = _exporter(tmp_path, "taken.build", "free.build")
    some = planner.export_planner(build="Saved", all_loadouts=True, overwrite=True)
    assert [Path(f["path"]).name for f in some["files"]] == ["free.build"]
    assert some["errors"] == ["taken.build: Couldn't open the file for writing."]


def test_a_stopped_hidden_pob_leaves_no_file(hidden_pob, monkeypatch, tmp_path):
    monkeypatch.setattr(common, "_guard", lambda: None)
    _saved(hidden_pob)
    hidden_pob.dies_at = "planner_export"
    assert "stopped" in planner.export_planner(folder=str(tmp_path / "out"), build="Saved")["error"]
    assert not (tmp_path / "out").exists()
    assert "expected_build" in planner.export_planner(build="Saved", expected_build="Open")["error"]


def test_the_exporter_keeps_what_it_would_write():
    collected, after = _planner(r"""
      Export.WriteFile = function(_, path)
        MakeDir("C:/Planner/")
        local file = assert(io.open(path, "w"))
        file:write("{\n", "}")
        file:close()
        return path
      end
      Export.ReadFile = function(path)
        local file = assert(io.open(path, "r"))
        return { name = file:read("*a"), passives = {} }
      end
      local open = io.open
      return ask("planner_export", { collect = true }) .. "," ..
        json.encode({ restored = io.open == open and MakeDir == nil })""")
    file = collected["files"][0]
    assert bytes.fromhex(file["bytes"]) == b"{\r\n}" and file["name"] == "{\n}"
    assert after == {"restored": True}
