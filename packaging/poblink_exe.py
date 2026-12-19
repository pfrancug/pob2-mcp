"""Entry point of the standalone PoBLink.exe: no arguments opens the window."""

import os
import sys

# The exe has no console: give libraries that log (uvicorn) somewhere to write.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

from poblink_mcp.cli import main  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) == 1:
        sys.argv.append("app")
    main()
