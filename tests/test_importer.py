"""The window's import: codes become files under a catalog; PoB is faked."""

import pytest

from pob2_mcp import importer
from pob2_mcp.tools import common
from pob2_mcp.live import BridgeClosedError

XML = '<PathOfBuilding2><Build level="92" className="Witch" ascendClassName="Lich"/></PathOfBuilding2>'


@pytest.fixture
def pob(tmp_path, monkeypatch):
    calls = []

    def fake(command, **params):
        calls.append((command, params))
        if command == "code_decode":
            return {"xml": XML}
        if command == "lib_list":
            return {"root": str(tmp_path), "entries": [
                {"kind": "folder", "name": "b", "path": "b/"},
                {"kind": "folder", "name": "A", "path": "A/"},
                {"kind": "folder", "name": "n", "path": "A/n/"},
                {"kind": "build", "name": "x", "path": "x.xml"}]}
        raise AssertionError(command)

    monkeypatch.setattr(common, "_request", fake)
    return tmp_path


def test_saves_under_new_catalog(pob):
    result = importer.import_code("abc", "guides/Ice")
    assert result["path"] == "guides/Ice/Lich 92.xml"
    assert (pob / "guides" / "Ice" / "Lich 92.xml").read_text(encoding="utf-8") == XML


def test_never_overwrites(pob):
    first = importer.import_code("abc", "c")
    second = importer.import_code("abc", "c")
    assert first["path"] == "c/Lich 92.xml" and second["path"] == "c/Lich 92 (2).xml"


def test_empty_catalog_uses_build_folder(pob):
    assert importer.import_code("abc", "  ")["path"] == "Lich 92.xml"


def test_catalog_stays_inside_build_folder(pob):
    with pytest.raises(RuntimeError, match="inside"):
        importer.import_code("abc", "../evil")


def test_catalog_name_is_cleaned():
    assert importer.clean_catalog('a:b\\c?/ d ') == "ab/c/d"


def test_empty_code(pob):
    with pytest.raises(RuntimeError, match="Paste"):
        importer.import_code("  ", "c")


def test_pob_not_connected(monkeypatch, tmp_path):
    def closed(*a, **k):
        raise BridgeClosedError("closed")

    monkeypatch.setattr(common, "_request", closed)
    with pytest.raises(RuntimeError, match="not connected"):
        importer.import_code("abc", "c")
    assert not list(tmp_path.iterdir())


def test_catalog_list_is_sorted_folders_only(pob):
    assert importer.list_catalogs() == ["A", "A/n", "b"]


def test_label_without_attributes():
    assert importer.build_label("<PathOfBuilding2/>")[0] == "Build"
    assert importer.build_label("not xml")[0] == "Build"
