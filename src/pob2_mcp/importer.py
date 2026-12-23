"""Import a build code into PoB's build folder (the window's "Import build" box).

The code (or a link from a build site PoB knows, such as poe.ninja) is turned into a build
document by Path of Building, then saved as a file under the chosen catalog (a folder in
PoB's build folder, created if missing). The build open in PoB is left alone. Nothing is
calculated here.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple
from xml.etree import ElementTree

from .live import BridgeCommandError, LiveError

_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{n}" for n in range(1, 10)), *(f"lpt{n}" for n in range(1, 10))}


def _request(command: str, **params: Any) -> Dict[str, Any]:
    from .tools import common  # heavy import, kept out of the window's start-up

    return common._request(command, **params)


def _pob_error(exc: Exception) -> str:
    if isinstance(exc, BridgeCommandError):
        return f"Path of Building refused: {exc}"
    return (f"Path of Building is not connected ({exc}). Start Path of Building with the pob2-mcp hooks "
            "(Inject / Start PoB above), then try again.")


def clean_part(text: str) -> str:
    """One file or folder name that Windows accepts."""
    name = _BAD_CHARS.sub("", text).strip().rstrip(". ")
    if name.lower() in _RESERVED:
        name = f"{name}_"
    return name


def clean_catalog(catalog: str) -> str:
    """The catalog as a relative folder path with "/" (empty = PoB's build folder itself)."""
    parts = [p for p in re.split(r"[\\/]+", catalog.strip()) if p.strip()]
    if any(p.strip() in (".", "..") for p in parts):
        raise ValueError("the catalog must stay inside PoB's build folder")
    cleaned = [clean_part(p) for p in parts]
    return "/".join(p for p in cleaned if p)


def list_catalogs() -> List[str]:
    """Folders in PoB's build folder (nested ones as "a/b"), for the dropdown."""
    reply = _request("lib_list", folder="", recursive=True)
    return sorted((e["path"].strip("/") for e in reply.get("entries", []) if e.get("kind") == "folder"),
                  key=str.lower)


def build_label(xml: str) -> Tuple[str, str]:
    """(file name, description) from the build document: ascendancy or class and level."""
    try:
        build = ElementTree.fromstring(xml).find("Build")
    except ElementTree.ParseError:
        build = None
    attrs = build.attrib if build is not None else {}
    cls = attrs.get("className") or ""
    asc = attrs.get("ascendClassName") or ""
    if asc.lower() in ("none", "nil"):
        asc = ""
    level = attrs.get("level") or ""
    who = asc or cls or "Build"
    stem = clean_part(f"{who} {level}".strip()) or "Imported build"
    return stem, f"{who}" + (f", level {level}" if level else "")


def free_name(folder: Path, stem: str) -> Path:
    """folder/stem.xml, or stem (2).xml, stem (3).xml ... when taken."""
    path = folder / f"{stem}.xml"
    n = 2
    while path.exists():
        path = folder / f"{stem} ({n}).xml"
        n += 1
    return path


def import_code(code_or_link: str, catalog: str) -> Dict[str, Any]:
    """Save the build behind a code or link into the catalog. Returns {"message", "path"};
    raises RuntimeError with a plain message on failure."""
    text = (code_or_link or "").strip()
    if not text:
        raise RuntimeError("Paste a build code or a link first.")
    try:
        folder_rel = clean_catalog(catalog)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    from .tools import build as build_tools

    try:
        code = build_tools._code_from(text)
        xml = _request("code_decode", code=code)["xml"]
        root = Path(_request("lib_list", folder="", recursive=False)["root"])
    except (BridgeCommandError, LiveError) as exc:
        raise RuntimeError(_pob_error(exc)) from exc
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    stem, what = build_label(xml)
    folder = root / folder_rel if folder_rel else root
    try:
        folder.mkdir(parents=True, exist_ok=True)
        target = free_name(folder, stem)
        with open(target, "x", encoding="utf-8", newline="") as handle:
            handle.write(xml)
    except OSError as exc:
        raise RuntimeError(f"Could not save the build: {exc}") from exc
    rel = f"{folder_rel}/{target.name}" if folder_rel else target.name
    return {"path": rel, "file": str(target),
            "message": f"Saved {what} as {rel}. Open it from PoB's build list."}
