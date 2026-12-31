"""Pytest bootstrap: make ``src/`` importable without installing the package."""

import os
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

# the optimisers' tests use stand-ins for PoB: no hidden copies of the real one beside them
os.environ["POB2_MCP_WORKERS"] = "0"


@pytest.fixture(autouse=True)
def own_bridge_key(monkeypatch, tmp_path):
    """Never the user's own key file."""
    from pob2_mcp import live
    monkeypatch.setattr(live, "KEY_FILE", tmp_path / "home" / "bridge-key")


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


MINIMAL_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    "<PathOfBuilding2>\n"
    '\t<Build className="Ranger" ascendClassName="Deadeye" level="90" mainSocketGroup="1" '
    'targetVersion="0_1" viewMode="TREE"/>\n'
    "\t<Calcs/>\n"
    '\t<Config activeConfigSet="1"/>\n'
    '\t<Import exportParty="false" useGeneratedItemText="true"/>\n'
    '\t<Items activeItemSet="1" showStatDifferences="true" weaponSet="1"/>\n'
    "\t<Notes/>\n"
    '\t<Party ShowAdvanceTools="false" append="false" destination="All"/>\n'
    '\t<Skills activeSkillSet="1"/>\n'
    '\t<Tree activeSpec="1"/>\n'
    '\t<TreeView searchStr="" showStatDifferences="true" zoomLevel="5" zoomX="0" zoomY="0"/>\n'
    "</PathOfBuilding2>\n"
)


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture(scope="session")
def fixture_paths() -> list[Path]:
    paths = []
    for path in sorted(FIXTURES.glob("*.xml")):
        data = path.read_bytes()
        # Skip other agents' in-progress placeholder files and non-build XML.
        if len(data) > 200 and b"<Build" in data:
            paths.append(path)
    assert len(paths) >= 10, f"expected 10+ fixtures, found {len(paths)}"
    return paths


@pytest.fixture
def minimal_xml() -> str:
    return MINIMAL_XML


@pytest.fixture
def minimal_build():
    import pob2_mcp

    return pob2_mcp.Build.loads(MINIMAL_XML)


@pytest.fixture
def full_build():
    import pob2_mcp

    return pob2_mcp.Build.load(FIXTURES / "full-featured.xml")


@pytest.fixture
def real_build():
    import pob2_mcp

    return pob2_mcp.Build.load(FIXTURES / "build01-real.xml")


@pytest.fixture
def multi_build():
    import pob2_mcp

    return pob2_mcp.Build.load(FIXTURES / "multi-set.xml")


class HiddenPob:
    """Stand-ins for PoB on screen and for its hidden copy (background.py). `on_screen` and
    `in_hidden` list the commands each was asked; `answers[command]`, a dict or a function of
    the request, is what both answer to one more command. `(PoB, build)` of a request is in
    its answer as `by` and `about`."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.on_screen: list[str] = []
        self.in_hidden: list[str] = []
        self.answers: dict = {}
        self.xml, self.name = "<PathOfBuilding2>open</PathOfBuilding2>", "Open"
        self.file: str | None = str(folder / "Open.xml")
        self.version, self.options = "0.28.1", "main.defaultGemQuality = 0"
        self.worker_version: str | None = None  # None: the running one
        self.no_start: str | None = None
        self.dies_at: str | None = None  # the hidden PoB stops when asked this
        self.workers: list = []

    def answer(self, by: str, about: str, command: str, params: dict) -> dict:
        found = self.answers.get(command)
        found = found(params) if callable(found) else found
        return {"ok": True, "by": by, "about": about, **(found or {})}


@pytest.fixture
def hidden_pob(monkeypatch, tmp_path):
    """The hidden PoB switched on, with stand-ins (see ``HiddenPob``)."""
    from pob2_mcp import background, engine, live, pob_calc, pob_whatif
    from pob2_mcp.tools import common

    pob = HiddenPob(tmp_path)

    class Screen(live.Bridge):
        def connect(self):
            return self

        def request(self, command, *, timeout=None, **params):
            pob.on_screen.append(command)
            expect = params.get("expect")
            if expect and expect not in (pob.name, pob.file):
                raise live.BridgeCommandError(f'the open build is "{pob.name}", not "{expect}"')
            if command == "read":
                return {"ok": True, "xml": pob.xml, "name": pob.name, "file": pob.file, "open_id": 1}
            if command == "lib_list":
                return {"ok": True, "root": str(pob.folder)}
            if command == "eval":
                return {"ok": True, "result": pob.version if params["code"] == engine._VERSION else pob.options}
            return pob.answer("screen", pob.name, command, params)

    class Worker(live.Bridge):
        def __init__(self, _pob_dir):
            super().__init__(frame_pump=False)
            self._sock, self.build = type("Sock", (), {"close": lambda _self: None})(), None
            self.loaded: list[str] = []
            pob.workers.append(self)

        def wait_ready(self, _seconds):
            if pob.no_start:
                raise live.LiveError(pob.no_start)

        def request(self, command, *, timeout=None, **params):
            if self._sock is None:
                raise live.LiveError("a hidden copy of Path of Building stopped")
            if command == pob.dies_at:
                self.close()
                raise live.BridgeClosedError(f"PoB closed the connection while handling '{command}'.\n  hint: retry")
            if command == "eval":
                return {"ok": True, "result": 321 if params["code"] == background._MEMORY
                        else pob.worker_version or pob.version}
            if command == "ping":
                return {"ok": True}
            pob.in_hidden.append(command)
            if command == "worker_load":
                self.build = None
                if "broken" in params["xml"]:
                    raise live.BridgeCommandError("PoB cannot load this build")
                self.build = params
                self.loaded.append(params["name"])
                return {"ok": True, "name": params["name"], "open_id": len(self.loaded)}
            if command == "read":
                return {"ok": True, "xml": self.build["xml"], "name": self.build["name"],
                        "file": self.build["file"], "open_id": len(self.loaded)}
            return pob.answer("hidden", self.build["name"], command, params)

    monkeypatch.setenv("POB2_MCP_WORKERS", "2")
    monkeypatch.setattr(engine, "Worker", Worker)
    monkeypatch.setattr(background, "_failed", None)
    monkeypatch.setattr(common, "LiveBridge", Screen)
    for module in (background, pob_calc, pob_whatif):
        monkeypatch.setattr(module, "Bridge", Screen)
    background.close()
    yield pob
    background.close()
