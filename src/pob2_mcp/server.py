"""The MCP server: Path of Building (PoE2) as tools for an LLM.

Every number a tool returns is Path of Building's own: builds are calculated by the
running PoB through the bridge (``lua/bridge.lua``). When PoB is not reachable a
tool says so; it never estimates.

Run it with ``pob2-mcp serve`` (stdio). The tools are in :mod:`pob2_mcp.tools`. Groups:

* control  - status, inject/detach the hooks, start/stop/restart PoB, bridge on/off,
             PoB version
* library  - list, open, create, save as, move and delete builds and folders, done
             by PoB itself in its own build folder
* build    - read the open build, its stats, skills and items; edit it (swap an item,
             change gems, level, passives, config); save it
* compare  - what-if: PoB's numbers before and after a set of changes, or for two
             saved builds, without touching the open build
* game data - search gems, uniques, item mods and passives, and passive paths, read
             live from PoB (no game data is stored in this project)
"""

from __future__ import annotations

from .tools.common import mcp  # importing pob2_mcp.tools registers every tool


def run(transport: str = "stdio", port: int = 49572) -> None:
    if transport == "stdio":
        mcp.run("stdio")
    else:
        mcp.run(transport, host="127.0.0.1", port=port)  # type: ignore[arg-type]
