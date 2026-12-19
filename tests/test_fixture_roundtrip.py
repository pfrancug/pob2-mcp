"""Round-trip guarantee for the fixture corpus.

Every build file in ``fixtures/`` (including the generated ones) must survive
load -> save and a forced full re-serialization without a single byte changing,
and the model parsed from the re-serialized bytes must equal the original model.
"""

from __future__ import annotations

import json
import pathlib

import pytest

from poblink_mcp import load
from poblink_mcp.parser import model_from_document
from poblink_mcp.xmlio import Document

FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "fixtures"

FILES = sorted(FIXTURES.glob("*.xml")) + sorted((FIXTURES / "generated").glob("*.xml"))


def _model_json(build) -> str:
    return json.dumps(model_from_document(build.document).model_dump(mode="json"),
                      sort_keys=True, default=str)


assert FILES, "fixture corpus missing"


@pytest.mark.parametrize("path", FILES, ids=[p.name for p in FILES])
def test_fixture_roundtrips_byte_for_byte(path, tmp_path):
    source = path.read_bytes()
    build = load(path)

    out = tmp_path / path.name
    build.save(out)
    assert out.read_bytes() == source, "load -> save changed the file"

    forced = build.serialize(force=True).encode("utf-8")
    assert forced == source, "full re-serialization changed the file"

    reparsed = model_from_document(Document.from_bytes(forced))
    assert json.dumps(reparsed.model_dump(mode="json"), sort_keys=True,
                      default=str) == _model_json(build)
