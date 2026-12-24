"""A real worker that has a build open (`worker_load` in lua/headless.lua). Needs PoB
installed; its files are only read, and the builds are the made-up ones in live/builds."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pob2_mcp import control, engine
from pob2_mcp.live import LiveError

BUILDS = Path(__file__).resolve().parent / "live" / "builds"
FILE = "C:/no such folder/bow.xml"

pytestmark = pytest.mark.skipif(not (control.pob_dir() / "Launch.lua").is_file(), reason="PoB is not installed")


def _xml(name):
    return (BUILDS / f"{name}.xml").read_text(encoding="utf-8")


def _start():
    worker = engine.Worker(control.pob_dir())
    try:
        worker.wait_ready(engine.START_SECONDS)
    except BaseException:
        worker.close()
        raise
    return worker


@pytest.fixture(scope="module")
def worker():
    worker = _start()
    yield worker
    worker.close()


@pytest.fixture
def bow(worker):
    worker.request("worker_load", xml=_xml("bow"), name="bow", file=FILE)
    return worker


#: requests that read the open build
READS = (
    ("info", {}), ("read", {}), ("look_taken", {}), ("look_config", {"limit": 1000}), ("set_list", {}),
    ("look_warnings", {}), ("look_breakdown", {"stat": "Life"}),
)


def _answers(worker):
    out = {}
    for cmd, args in READS + (("power_report", {"xml": _xml("weapon-set")}),):
        reply = dict(worker.request(cmd, **args))
        for key in ("id", "open_id"):
            reply.pop(key, None)
        out[cmd] = reply
    return out


def test_a_worker_starts_without_a_build_and_without_the_item_lists():
    worker = _start()
    try:
        assert worker.request("info")["open"] is False
        assert worker.eval("return next(main.uniqueDB.list) == nil and main.uniqueDB.loading") is True
    finally:
        worker.close()


def test_the_loaded_build_is_the_open_one(worker):
    reply = worker.request("worker_load", xml=_xml("bow"), name="bow", file=FILE)
    info = worker.request("info")
    for key, value in {"open": True, "name": "bow", "level": 85, "class": "Ranger", "ascendancy": "Deadeye",
                       "file": FILE, "dirty": False}.items():
        assert reply[key] == info[key] == value
    assert reply["open_id"] == info["open_id"]
    read = worker.request("read")
    assert (read["name"], read["file"], read["open_id"]) == ("bow", FILE, reply["open_id"])
    assert "Lightning Arrow" in read["xml"]
    assert worker.request("info", expect="bow")["open"]
    with pytest.raises(LiveError, match="not \"minion\""):
        worker.request("info", expect="minion")


def test_requests_about_the_open_build_answer(bow):
    answers = _answers(bow)
    assert answers["look_taken"]["total"] > 0
    assert answers["look_config"]["total"] > 0
    assert answers["set_list"]["tree"][0]["ascendancy"] == "Deadeye"
    assert len(answers["look_warnings"]["resists"]) == 4
    assert answers["power_report"]["changes"]
    assert bow.request("look_uniques", query="bow")["total"] > 0
    assert bow.eval("return next(main.rareDB.list) ~= nil") is True


def test_the_open_build_has_the_stored_numbers(bow):
    stored = json.loads((BUILDS.parent / "expected.json").read_text(encoding="utf-8"))
    if bow.eval(engine._VERSION) != stored["pob_version"]:
        pytest.skip("the stored numbers are from another PoB version")
    for stat in ("Life", "TotalEHP", "TotalDPS"):
        value = bow.eval(f"return main.modes.BUILD.calcsTab.mainOutput.{stat}")
        assert value == pytest.approx(stored["builds"]["bow"]["output"][stat], rel=1e-6)


def test_a_hidden_calculation_leaves_the_open_build_as_it_was(bow):
    before = _answers(bow)
    bow.request("calc", xml=_xml("minion"))
    assert _answers(bow) == before


def test_nothing_of_the_first_build_is_left_after_a_second(worker):
    worker.request("worker_load", xml=_xml("bow"), name="bow", file=FILE)
    _answers(worker)
    first = worker.request("info")["open_id"]
    assert worker.request("worker_load", xml=_xml("minion"), name="minion")["open_id"] != first
    assert "file" not in worker.request("info")
    fresh = _start()
    try:
        fresh.request("worker_load", xml=_xml("minion"), name="minion", file="")
        assert _answers(worker) == _answers(fresh)
    finally:
        fresh.close()


@pytest.mark.parametrize("xml, why", [
    ("<PathOfBuilding2><Build", "could not load"),
    ("<Other/>", "not a Path of Building 2"),
    ('<PathOfBuilding2><Build level="5" targetVersion="9_9"/></PathOfBuilding2>', "could not load"),
])
def test_a_build_pob_cannot_load_leaves_no_build_open(bow, xml, why):
    with pytest.raises(LiveError, match=why):
        bow.request("worker_load", xml=xml, name="bad", file="")
    assert bow.request("info")["open"] is False
    for cmd in ("read", "look_taken", "look_warnings"):
        with pytest.raises(LiveError, match="no build"):
            bow.request(cmd)
    assert bow.request("worker_load", xml=_xml("bow"), name="bow")["open"] is True


def test_without_xml_the_build_is_closed(bow):
    assert bow.request("worker_load")["open"] is False
    with pytest.raises(LiveError, match="no build"):
        bow.request("read")


@pytest.mark.parametrize("cmd", ["write", "save", "reload", "lib_open", "lib_new", "lib_save_as", "lib_move",
                                 "lib_delete", "lib_new_folder", "lib_delete_folder"])
def test_nothing_is_written_and_no_build_opened_another_way(bow, cmd):
    with pytest.raises(LiveError, match="writes no files"):
        bow.request(cmd, xml=_xml("minion"), path="bow", to="other", name="other")
    assert bow.request("info")["name"] == "bow"


def test_only_a_worker_knows_worker_load():
    assert "worker_load" not in (control.BRIDGE.parent / "bridge.lua").read_text(encoding="utf-8")
