"""Pytest bootstrap: make ``src/`` importable without installing the package."""

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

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
    import poblink_mcp

    return poblink_mcp.Build.loads(MINIMAL_XML)


@pytest.fixture
def full_build():
    import poblink_mcp

    return poblink_mcp.Build.load(FIXTURES / "full-featured.xml")


@pytest.fixture
def real_build():
    import poblink_mcp

    return poblink_mcp.Build.load(FIXTURES / "build01-real.xml")


@pytest.fixture
def multi_build():
    import poblink_mcp

    return poblink_mcp.Build.load(FIXTURES / "multi-set.xml")
