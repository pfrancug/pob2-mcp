"""Undo steps for edits made through the MCP tools.

Before each edit the open build's XML is kept in ``.state/undo/`` (the last
:data:`KEEP` steps), so ``undo_edit`` can put it back. Kept on disk so every
agent and server process shares one history.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .control import STATE_DIR

UNDO_DIR = STATE_DIR / "undo"
KEEP = 20


def _steps() -> List[Path]:
    if not UNDO_DIR.exists():
        return []
    return sorted(UNDO_DIR.glob("*.json"))


def push(xml: str, *, file: Optional[str], name: Optional[str], changes: Any) -> int:
    UNDO_DIR.mkdir(parents=True, exist_ok=True)
    path = UNDO_DIR / f"{time.time_ns()}.json"
    path.write_text(json.dumps({"file": file, "name": name, "changes": changes, "at": time.time(), "xml": xml}),
                    encoding="utf-8")
    steps = _steps()
    for old in steps[:-KEEP]:
        old.unlink(missing_ok=True)
    return min(len(steps), KEEP)


def peek() -> Optional[Dict[str, Any]]:
    steps = _steps()
    return json.loads(steps[-1].read_text(encoding="utf-8")) if steps else None


def pop() -> None:
    steps = _steps()
    if steps:
        steps[-1].unlink(missing_ok=True)


def count() -> int:
    return len(_steps())
