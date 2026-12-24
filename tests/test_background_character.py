"""import_character saves without touching the screen. The first half drives the real commands of
lua/character.lua in a worker (needs PoB installed) with a made-up character and a stand-in for
the game's API; nothing is downloaded. The second half is the tool, with stand-ins for both PoBs."""

from __future__ import annotations

import inspect
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest

from pob2_mcp import control, engine
from pob2_mcp.live import BridgeCommandError
from pob2_mcp.tools import character as character_tools, common

BUILDS = Path(__file__).resolve().parent / "live" / "builds"
LOGIN = "made-up-login"
NAME = "Reference_Duelist"
GUARD = common._guard  # the tool tests switch it off

needs_pob = pytest.mark.skipif(not (control.pob_dir() / "Launch.lua").is_file(), reason="PoB is not installed")


# ---------------------------------------------------------------------------
# a made-up character, in the shape PoB's Import tab reads
# ---------------------------------------------------------------------------
#: its passives: those of the build open in the worker, with a jewel socket, two quest rewards and
#: a pick-one quest reward added
PASSIVES = """
local bm = main.modes.BUILD
local spec, out = bm.spec, { hashes = {}, set1 = {}, set2 = {}, names = {} }
local function add(node, set)
  local list = set == 1 and out.set1 or set == 2 and out.set2 or out.hashes
  if not node.type:match("Start$") then table.insert(list, node.id) end
end
for _, node in pairs(spec.allocNodes) do add(node, node.allocMode) end
local best
for index, id in ipairs(bm.latestTree.jewelSlots) do
  local node = spec.nodes[id]
  if node and not node.alloc and node.path and (not best or #node.path < #best.path) then
    best, out.jewel = node, index - 1
  end
end
for _, node in ipairs(best.path) do if not node.alloc then add(node, 0) end end
out.socket = best.id
local free = {}
for id, node in pairs(spec.nodes) do
  if node.isQuestReward and not node.isMultipleChoiceVariant then free[#free + 1] = id end
end
table.sort(free)
out.quests = { free[1], free[2] }
table.insert(out.hashes, free[1]) table.insert(out.hashes, free[2])
for id, node in pairs(spec.nodes) do
  if node.isQuestReward and node.isMultipleChoiceVariant and node.options and node.options[2]
     and node.options[1].dn ~= node.options[2].dn and (not out.choice or id < out.choice) then
    out.choice, out.chosen = id, node.options[2].dn
  end
end
table.insert(out.hashes, out.choice)
out.names[tostring(out.choice)] = { name = out.chosen }
for id, node in pairs(spec.hashOverrides) do out.names[tostring(id)] = { name = node.dn } end
for _, list in ipairs({ out.hashes, out.set1, out.set2 }) do table.sort(list) end
return require("dkjson").encode(out)
"""


def _item(slot, name, base, mods=(), x=0, frame=2, **more):
    return {"id": f"{slot}-{x}", "inventoryId": slot, "x": x, "y": 0, "name": name, "typeLine": base, "baseType": base,
            "frameType": frame, "ilvl": 80, "explicitMods": [{"description": mod} for mod in mods], **more}


def _gem(name, level, support=False, socketed=()):
    return {"typeLine": name, "support": support, "properties": [
        {"name": "Level", "values": [[f"{level}", 0]]}, {"name": "[Quality]", "values": [["+12%", 1]]}],
        "socketedItems": list(socketed)}


def _character(passives):
    quality = [{"name": "[Quality]", "values": [["+20%", 1]]}]
    life = "+90 to maximum Life"
    return {
        "id": "made-up", "name": NAME, "class": "Master at Arms", "level": 88, "league": "Standard",
        "experience": 3000000001,
        "equipment": [
            _item("Weapon", "Ref Sword", "Shortsword", ["Adds 40 to 80 Physical Damage"], properties=quality,
                  sockets=[{"group": 0, "type": "rune"}], socketedItems=[{"baseType": "Iron Rune", "socket": 0}],
                  runeMods=["20% increased Physical Damage"]),
            _item("Offhand", "Ref Sword Two", "Shortsword", ["Adds 35 to 70 Physical Damage"]),
            _item("Weapon2", "Ref Club", "Felled Greatclub", ["Adds 80 to 140 Physical Damage"]),
            _item("Helm", "Ref Hat \u00e9", "Rusted Greathelm", [life, "+35% to [Resistances|Fire Resistance]"],
                  corrupted=True, properties=quality),
            _item("BodyArmour", "Ref Coat", "Rusted Cuirass", ["+130 to maximum Life\n80% increased Armour"]),
            _item("Gloves", "Ref Mitts", "Stocky Mitts", ["+70 to maximum Life"]),
            _item("Boots", "Ref Boots", "Rough Greaves", ["30% increased Movement Speed"]),
            _item("Ring", "Ref Ring", "Ruby Ring", ["+50 to maximum Life"], implicitMods=["+25% to Fire Resistance"]),
            _item("Ring2", "", "Topaz Ring", ["+20% to Lightning Resistance"], frame=1),
            _item("Amulet", "Ref Amulet", "Amber Amulet", ["+40 to Spirit"], enchantMods=["Allocates Blade Flurry"]),
            _item("Belt", "Ref Belt", "Rawhide Belt", [life]),
            _item("Flask", "", "Lesser Life Flask", frame=0), _item("Flask", "", "Lesser Mana Flask", x=1, frame=0),
            _item("Flask", "", "Ruby Charm", x=2, frame=0),
        ],
        "jewels": [_item("PassiveJewels", "Ref Jewel", "Ruby", ["12% increased Attack Damage"], x=passives["jewel"])],
        "skills": [
            _gem("Charged Slash", 19, socketed=[_gem("Brutality II", 1, True), _gem("Close Combat II", 1, True)]),
            _gem("Made-up Gem", 3, socketed=[_gem("Brutality II", 1, True)]),
            _gem("Sword Slash", 19), _gem("Mace Strike", 19),
        ],
        "passives": {
            "hashes": passives["hashes"], "specialisations": {"set1": passives["set1"], "set2": passives["set2"]},
            "skill_overrides": passives["names"], "jewel_data": {}, "quest_stats": ["+30 to [Spirit|Spirit]"],
            "mastery_effects": [], "alternate_ascendancy": None,
        },
    }


# ---------------------------------------------------------------------------
# the commands, in a worker
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def worker():
    worker = engine.Worker(control.pob_dir())
    try:
        worker.wait_ready(engine.START_SECONDS)
        yield worker
    finally:
        worker.close()


def _open(worker, build):
    worker.request("worker_load", xml=(BUILDS / f"{build}.xml").read_text(encoding="utf-8"), name=build)


@pytest.fixture(scope="module")
def data(worker):
    _open(worker, "weapon-set")
    passives = json.loads(worker.eval(PASSIVES))
    assert passives["set1"] and passives["set2"] and passives["choice"] and len(passives["quests"]) == 2
    return {"character": _character(passives), "passives": passives}


def _lua(text):
    assert "]==]" not in text
    return f"[==[{text}]==]"


def _api(worker, answer, login=True):
    """Stand in for PoB's calls to the game's API. `answer` is Lua that calls `callback`, or keeps
    it in `waiting` for later."""
    worker.eval(f"""
      main.api.authToken, main.api.refreshToken = {f'"{LOGIN}", "{LOGIN}-2"' if login else 'nil, nil'}
      asked, waiting = {{}}, nil
      function main.api:DownloadCharacterList(realm, callback)
        callback(require("dkjson").encode({{ characters = {{
          {{ name = "{NAME}", class = "Master at Arms", level = 88, league = "Standard" }} }} }}))
      end
      function main.api:DownloadCharacter(realm, name, callback)
        asked[#asked + 1] = realm .. "/" .. name
        {answer}
      end
      return true""")


def _gives(character):
    return f"callback({_lua(json.dumps({'character': character}))})"


def _empty_build(worker):
    """Open a new, empty build, as lib_new does in PoB on screen (a worker has no build list)."""
    worker.eval("""main.modes.BUILD, main.mode = _G.Pob2McpBridge.shared.hidden("Reference"), "BUILD" return true""")


def _on_screen_way(worker, **boxes):
    """What import_character(open=true) has PoB on screen do."""
    _empty_build(worker)
    worker.request("char_list")
    said = []
    for part in ("tree", "items"):
        worker.request("char_import", name=NAME.lower(), part=part, **boxes)
        status = worker.request("char_status")
        assert status["last_import"]["done"]
        said.append(status["status"])
        worker.request("info")  # PoB draws a frame between the two
    return worker.request("read")["xml"], said


def _hidden_way(worker, **boxes):
    _open(worker, "bow")
    worker.request("char_download", name=NAME)
    got = worker.request("char_data")
    return worker.request("apply_character", data=got["data"], tree=True, items=True, **boxes)


def _tab(worker):
    """All that shows on the Import tab, or is saved from it."""
    return worker.eval("""
      local tab, out = main.modes.BUILD.importTab, {}
      for _, key in ipairs({ "charImportMode", "lastRealm", "lastLeague", "lastCharacterHash", "lastCharList" }) do
        out[#out + 1] = tostring(tab[key])
      end
      out[#out + 1] = type(tab.charImportStatus) == "function" and "fn" or tab.charImportStatus
      out[#out + 1] = tab.controls.charSelect.selIndex .. "/" .. #tab.controls.charSelect.list
      return table.concat(out, "|")""")


@needs_pob
@pytest.mark.parametrize("boxes", [
    {}, {"delete_jewels": False, "delete_skills": False, "delete_equipment": False, "ignore_weapon_swap": True}])
def test_the_hidden_import_equals_the_one_on_screen(worker, data, boxes):
    _api(worker, _gives(data["character"]))
    expected, said = _on_screen_way(worker, **boxes)
    made = _hidden_way(worker, **boxes)
    assert made["xml"] == expected
    assert [step["pob_says"] for step in made["imported"]] == said
    assert "Made-up Gem" in made["messages"][0]
    # and that is the whole character, not two builds that are empty in the same way
    root, passives = ET.fromstring(made["xml"]), data["passives"]
    build, spec = root.find("Build"), root.find("Tree/Spec")
    assert [build.get(k) for k in ("className", "ascendClassName", "level")] == ["Duelist", "Master at Arms", "88"]
    nodes = {int(n) for n in spec.get("nodes").split(",")}
    assert {passives["socket"], passives["choice"], *passives["quests"], *passives["set1"], *passives["set2"]} <= nodes
    for number in ("1", "2"):
        saved = spec.find(f"WeaponSet{number}").get("nodes")
        assert {int(n) for n in saved.split(",")} == set(passives[f"set{number}"])
    assert spec.find("Overrides/VariantOverride") is not None
    assert [s.get("nodeId") for s in spec.iter("Socket") if s.get("itemId") != "0"] == [str(passives["socket"])]
    worn = {s.get("name") for s in root.iter("Slot") if s.get("itemId") not in (None, "0")}
    assert {"Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Ring 2", "Flask 1", "Flask 2", "Charm 1"} <= worn
    assert ("Weapon 1 Swap" in worn) is not boxes.get("ignore_weapon_swap", False)
    gems = [gem.get("nameSpec") for gem in root.iter("Gem")]
    assert {"Charged Slash", "Brutality II", "Close Combat II", "Sword Slash", "Mace Strike"} <= set(gems)


@needs_pob
def test_one_part_alone(worker, data):
    _open(worker, "bow")
    text = json.dumps(data["character"])
    tree = worker.request("apply_character", data=text, tree=True, items=False)
    assert [step["part"] for step in tree["imported"]] == ["tree"] and "messages" not in tree
    assert "Charged Slash" not in tree["xml"] and "Ref Hat" not in tree["xml"]
    items = worker.request("apply_character", data=text, tree=False, items=True)
    assert "Charged Slash" in items["xml"] and "Ref Hat" in items["xml"]
    assert ET.fromstring(items["xml"]).find("Build").get("className") != "Duelist"


@needs_pob
def test_the_open_build_and_its_import_tab_stay_as_they_are(worker, data):
    _open(worker, "bow")
    _api(worker, _gives(data["character"]))

    def screen():
        info = worker.request("info")
        return worker.request("read")["xml"], info["dirty"], info["open_id"], info["name"], _tab(worker), \
            worker.eval("return #main.popups")

    before = screen()
    worker.request("char_download", name=NAME)
    got = worker.request("char_data")
    assert screen() == before
    assert got["character"] == NAME and json.loads(got["data"])["name"] == NAME
    worker.request("apply_character", data=got["data"], tree=True, items=True)
    assert screen() == before
    with pytest.raises(BridgeCommandError, match="no character was downloaded"):
        worker.request("char_data")  # it is handed over once


@needs_pob
def test_a_download_takes_time(worker, data):
    _open(worker, "bow")
    _api(worker, "waiting = callback")
    before = _tab(worker)
    worker.request("char_download", name=NAME)
    assert worker.request("char_data")["busy"] and _tab(worker) == before
    worker.eval(f"local callback = waiting {_gives(data['character'])} return true")
    assert json.loads(worker.request("char_data")["data"])["level"] == 88 and _tab(worker) == before


@needs_pob
def test_the_login_is_in_no_answer(worker, data):
    _open(worker, "bow")
    _api(worker, _gives(data["character"]))
    answers = [worker.request("char_status"), worker.request("char_download", name=NAME), worker.request("char_data")]
    answers.append(worker.request("apply_character", data=answers[-1]["data"], tree=True, items=True))
    assert LOGIN not in json.dumps(answers)


@needs_pob
def test_a_download_that_fails_says_why(worker):
    _open(worker, "bow")
    before = _tab(worker)

    def ask():
        worker.request("char_download", name=NAME)
        answer = worker.request("char_data")
        assert not answer["busy"] and "data" not in answer
        return answer

    _api(worker, 'callback(os.time() + 30, "Response code: 429")')
    assert re.search(r"try again in (29|30) seconds", ask()["status"])
    _api(worker, 'callback("", "Response code: 404")')
    assert "404" in ask()["status"]
    _api(worker, 'callback("false")')
    assert "Failed to retrieve" in ask()["status"]
    _api(worker, 'callback("<html>")')
    assert "Error processing" in ask()["status"]
    _api(worker, 'callback("{}")')
    assert "sent no character" in ask()["status"]
    assert _tab(worker) == before


@needs_pob
def test_a_login_that_ran_out(worker):
    _open(worker, "bow")
    _api(worker, "", login=False)
    with pytest.raises(BridgeCommandError, match="not logged in"):
        worker.request("char_download", name=NAME)
    _api(worker, "self.authToken, self.refreshToken = nil, nil callback(nil, self.ERROR_NO_AUTH, false)")
    worker.eval('main.modes.BUILD.importTab.charImportMode = "SELECTCHAR" return true')
    worker.request("char_download", name=NAME)
    answer = worker.request("char_data")
    assert answer["logged_in"] is False and "data" not in answer
    # PoB's own tab offers the login again, as it does after its own import
    assert worker.request("char_status")["mode"] == "AUTHENTICATION"


@needs_pob
def test_only_a_name_goes_into_the_address(worker):
    _open(worker, "bow")
    _api(worker, 'callback("false")')
    for name in ("", "../profile", "a?b=c", "a#b", "a b", "a%2Fb", "a&b"):
        with pytest.raises(BridgeCommandError, match="not a character name"):
            worker.request("char_download", name=name)
    assert worker.eval("return #asked") == 0
    worker.request("char_download", name="J\u00f6rg_Two")
    assert worker.eval("return asked[1]") == "poe2/J\u00f6rg_Two"


@needs_pob
def test_a_character_pob_cannot_import(worker):
    _open(worker, "bow")
    before = worker.request("read")["xml"]
    with pytest.raises(BridgeCommandError, match="could not import"):
        worker.request("apply_character", data='{"name": "X", "class": "Duelist"}', tree=True, items=True)
    with pytest.raises(BridgeCommandError, match="not a character"):
        worker.request("apply_character", data="[]", tree=True, items=True)
    assert worker.request("read")["xml"] == before


# ---------------------------------------------------------------------------
# the tool
# ---------------------------------------------------------------------------
XML = '<PathOfBuilding2><Build level="88" className="Duelist"/></PathOfBuilding2>'
#: commands that change what PoB shows
SHOWS = {"lib_new", "lib_open", "lib_save_as", "write", "save", "reload", "char_import", "char_list"}


@pytest.fixture
def pob(hidden_pob, monkeypatch):
    applied = []
    hidden_pob.applied = applied

    def apply(params):
        applied.append(params)
        return {"xml": XML, "imported": [{"part": "tree", "pob_says": "imported"}],
                "character": {"name": hidden_pob.character, "level": 88}}

    hidden_pob.character = NAME
    hidden_pob.answers.update({
        "char_status": {"logged_in": True, "mode": "SELECTCHAR", "busy": False,
                        "characters": [{"name": NAME}, {"name": "Other"}]},
        "char_download": lambda params: {"started": True, "character": params["name"]},
        "char_data": {"busy": False, "logged_in": True, "character": NAME, "data": "the character"},
        "apply_character": apply, "info": {"open": True},
        "calc": {"output": {"Life": 1000.0}, "level": 88, "class": "Duelist", "ascendancy": "Master at Arms"}})
    monkeypatch.setattr(common, "_guard", lambda: None)
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    return hidden_pob


def _files(pob):
    return sorted(p.relative_to(pob.folder).as_posix() for p in pob.folder.rglob("*") if p.is_file())


def test_the_tool_saves_and_leaves_the_screen_alone(pob):
    answer = character_tools.import_character(NAME, ignore_weapon_swap=True)
    assert answer["path"] == f"imports/{NAME}.xml" and answer["stats"] == {"Life": 1000.0}
    assert answer["character"]["name"] == NAME and answer["imported"] and "slower_because" not in answer
    assert (pob.folder / answer["path"]).read_text(encoding="utf-8") == XML
    assert not SHOWS & set(pob.on_screen) and not {"apply_character", "calc"} & set(pob.on_screen)
    assert {"apply_character", "calc"} <= set(pob.in_hidden)
    sent = pob.applied[0]
    assert sent["data"] == "the character" and sent["tree"] and sent["items"] and sent["ignore_weapon_swap"]
    assert "the character" not in json.dumps(answer)


def test_a_taken_name_gets_a_number_and_a_taken_path_is_refused(pob):
    paths = [character_tools.import_character(NAME)["path"] for _ in range(2)]
    assert paths == [f"imports/{NAME}.xml", f"imports/{NAME} (2).xml"]
    assert character_tools.import_character(NAME, save_as="guides/Mine.xml")["path"] == "guides/Mine.xml"
    assert character_tools.import_character(NAME, save_as="Mine")["path"] == "Mine.xml"
    pob.on_screen.clear()
    assert "exists already" in character_tools.import_character(NAME, save_as="guides/Mine")["error"]
    assert "inside" in character_tools.import_character(NAME, save_as="../out")["error"]
    assert "nothing to import" in character_tools.import_character(NAME, tree=False, items=False)["error"]
    assert "char_download" not in pob.on_screen and len(_files(pob)) == 4


def test_without_a_login_nothing_is_downloaded(pob):
    pob.answers["char_status"] = {"logged_in": False}
    assert "character_login" in character_tools.import_character(NAME)["error"]
    assert "char_download" not in pob.on_screen and not _files(pob)


def test_a_login_that_runs_out_meanwhile(pob):
    pob.answers["char_data"] = {"busy": False, "logged_in": False, "character": NAME, "status": "Not authenticated"}
    assert "has run out" in character_tools.import_character(NAME)["error"] and not _files(pob)


def test_the_rate_limit_is_waited_out(pob):
    replies = [{"busy": True, "logged_in": True}, {"busy": False, "logged_in": True, "character": NAME,
                                                   "status": "too fast, try again in 9 seconds."},
               {"busy": False, "logged_in": True, "character": NAME, "data": "d"}]
    pob.answers["char_data"] = lambda _params: replies.pop(0)
    assert "path" in character_tools.import_character(NAME)
    assert pob.on_screen.count("char_download") == 2


def test_another_spelling_and_an_unknown_name(pob):
    asked = []

    def download(params):
        asked.append(params["name"])
        return {"character": params["name"]}

    def handed(_params):
        found = {"data": "d"} if asked[-1] == NAME else {"status": "try again (Response code: 404)"}
        return {"busy": False, "logged_in": True, "character": asked[-1], **found}

    pob.answers.update(char_download=download, char_data=handed)
    assert character_tools.import_character(NAME.upper())["path"] == f"imports/{NAME}.xml"
    assert asked == [NAME.upper(), NAME]
    error = character_tools.import_character("Nobody")["error"]
    assert "no character called 'Nobody'" in error and "Other" in error


def test_a_failed_download_is_reported(pob):
    pob.answers["char_data"] = {"busy": False, "logged_in": True, "character": NAME, "status": "Response code: 500"}
    assert "500" in character_tools.import_character(NAME)["error"]
    pob.answers["char_data"] = {"busy": False, "logged_in": True, "character": "Other", "data": "d"}
    assert "another import" in character_tools.import_character(NAME)["error"]
    assert not _files(pob) and pob.on_screen.count("char_download") == 2


def test_a_character_that_stops_the_hidden_pob_never_reaches_the_screen(pob):
    pob.dies_at = "apply_character"
    assert "not saved" in character_tools.import_character(NAME)["error"]
    assert not _files(pob) and "apply_character" not in pob.on_screen


def test_without_a_hidden_pob_a_copy_that_does_not_show_is_used(pob):
    pob.no_start = "no memory"
    answer = character_tools.import_character(NAME)
    assert answer["slower_because"] == "no memory" and _files(pob) == [answer["path"]]
    assert not SHOWS & set(pob.on_screen)


def test_a_pob_with_the_older_bridge_is_not_asked(pob, monkeypatch):
    monkeypatch.setattr(common, "_guard", GUARD)
    for name, value in {"auto_reinject": None, "version": {}, "bridge_file_version": "1.42", "port_open": True}.items():
        monkeypatch.setattr(control, name, lambda *_args, _value=value, **_kwargs: _value)
    pob.answers["ping"] = {"bridge": "1.41"}
    error = character_tools.import_character(NAME)["error"]
    assert "older bridge (1.41, installed 1.42)" in error and "pob_restart" in error
    assert pob.on_screen == ["ping"] and not _files(pob)


def test_opening_it_and_the_open_build_stay_as_they_were(pob, monkeypatch):
    class Session:
        """LiveSession, without the way to a PoB that runs."""

        def __init__(self, expect=""):
            self.expect = expect

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def read_xml(self):
            return pob.xml

        def info(self):
            return SimpleNamespace(file=pob.file, name=pob.name)

    steps = []
    monkeypatch.setattr(character_tools, "LiveSession", Session)
    monkeypatch.setattr(character_tools.undo, "push", lambda *args, **kwargs: steps.append(kwargs))
    done = {"logged_in": True, "mode": "SELECTCHAR", "busy": False, "characters": [{"name": NAME}],
            "last_import": {"done": True}, "status": "imported"}
    pob.answers.update(char_status=done, lib_new={"name": "Open"}, char_import={"character": NAME})
    answer = character_tools.import_character(NAME, open=True)
    assert len(answer["imported"]) == 2 and {"lib_new", "char_import"} <= set(pob.on_screen)
    assert "char_download" not in pob.on_screen and not _files(pob)
    pob.on_screen.clear()
    assert "undo" in character_tools.import_character(NAME, new_build=False) and len(steps) == 1
    assert "lib_new" not in pob.on_screen and "char_import" in pob.on_screen
    assert list(inspect.signature(character_tools.import_character).parameters)[-1] == "open"
