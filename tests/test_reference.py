"""The reference-build check in ``tests/live/reference.py``, without Path of Building."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

from pob2_mcp.pob_calc import PoBCalc, PoBCalcError, PoBGroup

SCRIPT = Path(__file__).resolve().parent / "live" / "reference.py"
spec = importlib.util.spec_from_file_location("reference", SCRIPT)
reference = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reference)


class FakeBridge:
    def __init__(self, **_kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        pass


@pytest.fixture
def pob(tmp_path, monkeypatch):
    """Two small builds and a PoB whose numbers the test can change."""
    builds = tmp_path / "builds"
    builds.mkdir()
    for name in ("one", "two"):
        (builds / f"{name}.xml").write_text(f"<PathOfBuilding2>{name}</PathOfBuilding2>", encoding="utf-8")
    answer = {"life": 1000.0, "error": None}

    def calculate(_xml, *, bridge):
        if answer["error"]:
            raise answer["error"]
        group = PoBGroup(1, None, True, "Spark", [], [], [], [], {"TotalDPS": 50.0}, {"TotalDPS": 7.0, "Other": 1.0})
        return PoBCalc(output={"Life": answer["life"], "NotStored": 1.0}, groups=[group], class_name="Witch")

    monkeypatch.setattr(reference, "BUILDS", builds)
    monkeypatch.setattr(reference, "EXPECTED", tmp_path / "expected.json")
    monkeypatch.setattr(reference, "Bridge", FakeBridge)
    monkeypatch.setattr(reference, "calculate", calculate)
    monkeypatch.setattr(reference.control, "installed_version", lambda: {"version": "9.9", "branch": None})
    return answer


def test_stored_numbers_belong_to_the_build_files():
    stored = json.loads(reference.EXPECTED.read_text(encoding="utf-8"))
    paths = {p.stem: p for p in reference.BUILDS.glob("*.xml")}
    assert stored["pob_version"]
    assert set(stored["builds"]) == set(paths) == {"bow", "minion", "support", "weapon-set", "multi-skill"}
    for name, path in paths.items():
        assert stored["builds"][name]["file_sha256"] == reference.build_hash(path)


def test_update_then_compare(pob, capsys):
    assert reference.main(["--update"]) == 0
    stored = json.loads(reference.EXPECTED.read_text(encoding="utf-8"))
    assert stored["pob_version"] == "9.9"
    assert stored["builds"]["one"]["output"] == {"Life": 1000.0}
    assert stored["builds"]["one"]["groups"][0]["minion"] == {"TotalDPS": 7.0}
    assert reference.main([]) == 0
    pob["life"] = 1100.0
    assert reference.main(["one"]) == 1
    assert "output Life: 1000 -> 1100 (+10.00%)" in capsys.readouterr().out


def test_no_stored_numbers_or_changed_file_is_not_a_pass(pob, capsys):
    assert reference.main([]) == 2
    assert reference.main(["--update"]) == 0
    (reference.BUILDS / "one.xml").write_text("<PathOfBuilding2>new</PathOfBuilding2>", encoding="utf-8")
    assert reference.main([]) == 2
    assert "one: the build file changed" in capsys.readouterr().out


def test_failed_update_keeps_the_stored_numbers(pob):
    assert reference.main(["--update"]) == 0
    before = reference.EXPECTED.read_bytes()
    pob["error"] = PoBCalcError("bad build")
    assert reference.main(["--update"]) == 2
    assert reference.EXPECTED.read_bytes() == before


def test_bad_arguments(pob):
    assert reference.main(["three"]) == 2
    assert reference.main(["--update", "one"]) == 2


def test_differences():
    old = {"output": {"Life": 100.0, "Speed": 1.0}, "groups": [{"skill": "Spark", "output": {"TotalDPS": 5.0}}]}
    new = copy.deepcopy(old)
    new["output"]["Life"] += 1e-9
    assert reference.differences(old, new) == []
    del new["output"]["Speed"]
    new["output"]["Mana"] = 3.0
    new["groups"].append({"skill": "Comet", "output": {}})
    assert reference.differences(old, new) == [
        "output Speed: 1.0 -> nothing",
        "output Mana: nothing -> 3.0",
        "groups 2 (Comet): nothing -> numbers",
    ]
