# Test fixtures

Path of Building (PoE2) build files used by the tests in `tests/`.

* `build-001-ranger-level1-blank.xml` is a real PoB save, copied byte for byte.
* The other `build-0NN-*.xml` files were generated from that layout with real class,
  node, gem and item ids from PoB's data; they cover classes, ascendancies, minions,
  attribute overrides, multiple item/skill/tree sets and odd values.
* `full-featured.xml`, `multi-set.xml`, `build01-real.xml` and the small edge-case files
  are hand-written inputs for the file layer (round trip, editing, validation).

Nothing here is read by the MCP server; it only serves the tests.
