"""The MCP tools, one module per group (the pages under ``docs/tools/``). Importing this
package registers every tool on :data:`common.mcp`."""

from . import common
from . import setup
from . import changes
from . import build
from . import character
from . import sets
from . import evaluate
from . import compare
from . import rankings
from . import timeless
from . import optimise
from . import solve
from . import checks
from . import game_data
from . import ingame
from . import party
from . import planner
from . import versions

__all__ = ["common", "setup", "changes", "build", "character", "sets", "evaluate", "compare", "rankings", "optimise",
           "solve", "checks", "game_data", "ingame", "party", "planner", "timeless", "versions"]
