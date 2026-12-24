"""Undo steps for edits made through the MCP tools.

Before each edit of the build open in PoB its XML is kept in ``.state/undo/`` (the last
:data:`KEEP` steps), so ``undo_edit`` can put it back. Kept on disk so every
agent and server process shares one history.

Edits of a saved build that is not open have a history of their own for each file, in
``.state/undo/files/<file>/``: the text of the file before the edit and the hash of what the
edit wrote. The two kinds never mix, and a server of an older version, which only looks in
``.state/undo/`` itself, does not see the files' steps.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .control import STATE_DIR

UNDO_DIR = STATE_DIR / "undo"
KEEP = 20
#: steps of all files together; each file keeps up to KEEP
KEEP_FILES = 200


def _in(folder: Path) -> List[Path]:
    return sorted(folder.glob("*.json")) if folder.exists() else []


def _steps() -> List[Path]:
    return _in(UNDO_DIR)


def _load(step: Path) -> Dict[str, Any]:
    return json.loads(step.read_text(encoding="utf-8"))


def _write(folder: Path, step: Dict[str, Any]) -> int:
    """Keep a step as the newest of its folder; returns how many the folder has."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{time.time_ns()}.json").write_text(json.dumps({**step, "at": time.time()}), encoding="utf-8")
    steps = _in(folder)
    for old in steps[:-KEEP]:
        old.unlink(missing_ok=True)
    return min(len(steps), KEEP)


# -- the build open in PoB ---------------------------------------------------------------
def push(xml: str, *, file: Optional[str], name: Optional[str], changes: Any) -> int:
    return _write(UNDO_DIR, {"file": file, "name": name, "changes": changes, "xml": xml})


def peek() -> Optional[Dict[str, Any]]:
    steps = _steps()
    return _load(steps[-1]) if steps else None


def pop() -> None:
    steps = _steps()
    if steps:
        steps[-1].unlink(missing_ok=True)


def count() -> int:
    return len(_steps())


# -- saved builds ------------------------------------------------------------------------
def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_dir(file: Path) -> Path:
    key = os.path.normcase(str(Path(file).resolve())).casefold()
    return UNDO_DIR / "files" / hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()[:24]


def push_file(file: Path, before: bytes, after: bytes, *, name: str, changes: Any) -> int:
    """Keep the bytes a saved build's file had before an edit, and the hash of what it has now."""
    kept = _write(_file_dir(file), {"file": str(file), "name": name, "changes": changes,
                                    "xml": before.decode("utf-8"), "after": digest(after)})
    every = sorted((UNDO_DIR / "files").glob("*/*.json"), key=lambda step: step.name)
    for old in every[:-KEEP_FILES]:
        old.unlink(missing_ok=True)
        try:
            old.parent.rmdir()  # only when it was the file's last step
        except OSError:
            pass
    return kept


def peek_file(file: Path) -> Optional[Dict[str, Any]]:
    """The last step of a file: `xml` (encode it as UTF-8 for the same bytes) and `after`."""
    steps = _in(_file_dir(file))
    return _load(steps[-1]) if steps else None


def pop_file(file: Path) -> None:
    steps = _in(_file_dir(file))
    if steps:
        steps[-1].unlink(missing_ok=True)


def count_file(file: Path) -> int:
    return len(_in(_file_dir(file)))
