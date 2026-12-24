"""import_build saves without opening, and the build module's read tools take a saved build."""

import pytest

from pob2_mcp.live import BridgeCommandError
from pob2_mcp.tools import build as build_tools, compare

XML = ('<PathOfBuilding2><Build level="92" className="Witch" ascendClassName="Lich" mainSocketGroup="1"/>'
       '<Items activeItemSet="1"/><Skills activeSkillSet="1"/><Tree activeSpec="1"/></PathOfBuilding2>')
CALC = {"output": {"Life": 1000.0}, "level": 92, "class": "Witch", "ascendancy": "Lich"}
#: commands that change what PoB shows
SHOWS = {"lib_new", "lib_open", "lib_save_as", "write", "save", "reload"}


@pytest.fixture
def pob(hidden_pob):
    hidden_pob.answers.update({"code_decode": {"xml": XML}, "calc": CALC, "info": {"open": True},
                               "code_site": {"download_url": "https://example.invalid/raw"}})
    return hidden_pob


def _files(pob):
    return sorted(p.relative_to(pob.folder).as_posix() for p in pob.folder.rglob("*") if p.is_file())


def test_import_saves_and_leaves_the_screen_alone(pob):
    answer = build_tools.import_build("abc")
    assert answer["path"] == "imports/Lich 92.xml" and "open_build" in answer["note"]
    assert (answer["class"], answer["ascendancy"], answer["level"]) == ("Witch", "Lich", 92)
    assert (pob.folder / "imports" / "Lich 92.xml").read_text(encoding="utf-8") == XML
    assert not SHOWS & set(pob.on_screen) and "calc" not in pob.on_screen and "calc" in pob.in_hidden


def test_import_reads_a_link(pob, monkeypatch):
    fetched = []
    monkeypatch.setattr(build_tools, "_http", lambda url: fetched.append(url) or "abc")
    assert build_tools.import_build("https://example.invalid/x", name="Mine")["path"] == "imports/Mine.xml"
    assert fetched == ["https://example.invalid/raw"] and not SHOWS & set(pob.on_screen)


def test_a_taken_name_is_never_overwritten(pob):
    paths = [build_tools.import_build("abc", name="A")["path"] for _ in range(3)]
    assert paths == ["imports/A.xml", "imports/A (2).xml", "imports/A (3).xml"]
    kept = pob.folder / "guides" / "Ice.xml"
    kept.parent.mkdir()
    kept.write_text("mine", encoding="utf-8")
    pob.on_screen.clear()
    assert "exists already" in build_tools.import_build("abc", save_as="guides/Ice")["error"]
    assert kept.read_text(encoding="utf-8") == "mine" and "code_decode" not in pob.on_screen
    assert build_tools.import_build("abc", save_as="guides/Fire.xml")["path"] == "guides/Fire.xml"


@pytest.mark.parametrize("args", [{"name": "../../out"}, {"name": "a..b/c"}, {"name": "C:\\x"}])
def test_a_name_stays_in_the_imports_folder(pob, args):
    path = build_tools.import_build("abc", **args)["path"]
    assert path.startswith("imports/") and path.count("/") == 1 and ".." not in path
    assert _files(pob) == [path]


def test_a_name_from_the_build_stays_in_the_folder(pob):
    pob.answers["code_decode"] = {"xml": XML.replace("Lich", "../../Lich")}
    path = build_tools.import_build("abc")["path"]
    assert _files(pob) == [path] and path.startswith("imports/")


def test_save_as_stays_in_the_build_folder(pob):
    assert "inside" in build_tools.import_build("abc", save_as="../out")["error"]
    assert not _files(pob)


def test_a_build_pob_refuses_is_not_saved(pob):
    def refuse(_params):
        raise BridgeCommandError("PoB could not load this build: damaged")

    pob.answers["calc"] = refuse
    assert "damaged" in build_tools.import_build("abc")["error"]
    pob.answers["code_decode"] = {"xml": "<PathOfBuilding><Build/></PathOfBuilding>"}
    assert "Path of Exile 2" in build_tools.import_build("abc")["error"]
    assert not _files(pob) and not (pob.folder / "imports").exists()


def test_a_build_that_stops_the_hidden_pob_never_reaches_the_screen(pob):
    pob.dies_at = "calc"
    assert "not saved" in build_tools.import_build("abc")["error"]
    assert not _files(pob) and "calc" not in pob.on_screen


def test_import_without_an_open_build(pob):
    pob.answers["info"] = {"open": False}
    assert build_tools.import_build("abc")["path"] == "imports/Lich 92.xml"
    assert "calc" in pob.on_screen and "read" not in pob.on_screen


def test_import_can_still_open_it(pob):
    answer = build_tools.import_build("abc", name="Open", open=True)
    assert "opened" in answer and "lib_new" in pob.on_screen and not _files(pob)
    build_tools.import_build("abc", name="Open", open=True, save_as="x")
    assert "lib_save_as" in pob.on_screen


def test_an_imported_build_can_be_compared(pob):
    path = build_tools.import_build("abc")["path"]
    pob.xml = XML
    answer = compare.compare_builds(path, differences=False)
    assert "error" not in answer


def test_quick_reads_use_the_hidden_pob_only_for_a_saved_build(pob):
    (pob.folder / "S.xml").write_text(XML, encoding="utf-8")
    pob.xml = XML
    pob.answers["skill_options"] = {"groups": []}
    tools = [build_tools.get_build, build_tools.get_build_xml, build_tools.list_sets,
             build_tools.list_config, lambda **kw: build_tools.get_item("Helmet", **kw)]
    for tool in tools:
        assert "error" not in tool() and "error" not in tool(build="open")
    assert not pob.workers
    for tool in [*tools, build_tools.skill_options]:  # skill_options also works there for the open build
        pob.on_screen.clear()
        assert tool(build="S")["build"] == "S.xml"
        assert "info" not in pob.on_screen and "read" not in pob.on_screen


def test_get_stats_works_in_the_hidden_pob(pob):
    pob.xml = XML
    assert build_tools.get_stats(["Life"])["build"] == "Open"
    given = build_tools.get_stats(["Life"], xml=XML)
    assert given["build"] == "the XML given" and given["stats"] == {"Life": 1000.0}
    assert "calc" in pob.in_hidden and "calc" not in pob.on_screen
    assert "not both" in build_tools.get_stats(xml=XML, build="S")["error"]
    pob.answers["info"] = {"open": False}
    assert "slower_because" in build_tools.get_stats(["Life"], xml=XML)
