"""poblink_mcp - Path of Building (PoE2) as an MCP server, plus a faithful build-file layer.

PoB does every calculation; this package drives it through the bridge
(:mod:`poblink_mcp.live`, :mod:`poblink_mcp.pob_calc`), controls it (:mod:`poblink_mcp.control`)
and exposes all of that as MCP tools (:mod:`poblink_mcp.server`).

The file layer reads and edits build XML without PoB::

    import poblink_mcp

    build = poblink_mcp.Build.load("build.xml")
    build.get_item("Helmet").mods.add("+50 to maximum Life")
    build.allocate(50459)
    print(build.to_xml())

Untouched documents serialize back byte-for-byte; edits change only the elements
that were modified. PoB's ``"nil"`` values (unset Lua fields) read as "not set".
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Union

__version__ = "0.2.0"

from .api import (  # noqa: E402
    Build,
    BuildEditor,
    ConfigHandle,
    GemHandle,
    ItemHandle,
    ItemsHandle,
    ItemModsHandle,
    MetaHandle,
    NotesHandle,
    SetupHandle,
    SkillsHandle,
    TreeHandle,
)
from .diff import Change, DiffResult, diff_builds, diff_files  # noqa: E402
from .exceptions import (  # noqa: E402
    EditError,
    ModelError,
    NotFoundError,
    ParseError,
    PoB2Error,
    SaveError,
    ValidationError,
)
from .itemtext import ItemText  # noqa: E402
from .models import (  # noqa: E402
    BuildMeta,
    BuildModel,
    Config,
    ConfigSet,
    Gem,
    Item,
    ItemMod,
    Items,
    ItemSet,
    ItemSlot,
    Notes,
    Party,
    Placeholder,
    PlayerStat,
    Skill,
    Skills,
    SkillSet,
    Tree,
    TreeSpec,
    TreeView,
)
from .parser import model_from_document, parse_build_file, parse_build_string  # noqa: E402
from .validation import Issue, ValidationReport, validate_build, validate_file  # noqa: E402
from .xmlio import Document  # noqa: E402

PathLike = Union[str, Path]

__all__ = [
    "__version__",
    "Build",
    "BuildEditor",
    "BuildModel",
    "BuildMeta",
    "Document",
    "ItemText",
    "Item",
    "ItemMod",
    "Items",
    "ItemSet",
    "ItemSlot",
    "Gem",
    "Skill",
    "Skills",
    "SkillSet",
    "Tree",
    "TreeSpec",
    "TreeView",
    "Config",
    "ConfigSet",
    "Placeholder",
    "PlayerStat",
    "Notes",
    "Party",
    "ItemHandle",
    "ItemModsHandle",
    "ItemsHandle",
    "SetupHandle",
    "GemHandle",
    "SkillsHandle",
    "TreeHandle",
    "ConfigHandle",
    "NotesHandle",
    "MetaHandle",
    "Change",
    "DiffResult",
    "diff_builds",
    "diff_files",
    "Issue",
    "ValidationReport",
    "validate_build",
    "validate_file",
    "load",
    "loads",
    "save",
    "parse_build_file",
    "parse_build_string",
    "model_from_document",
    "serialize_build",
    "save_build_file",
    "PoB2Error",
    "ParseError",
    "ValidationError",
    "SaveError",
    "ModelError",
    "NotFoundError",
    "EditError",
]


def load(path: PathLike, *, validate: bool = False) -> Build:
    """Load a build from *path*."""
    return Build.load(path, validate=validate)


def loads(data: Union[str, bytes], *, validate: bool = False) -> Build:
    """Load a build from XML string/bytes."""
    return Build.loads(data, validate=validate)


def save(build: Build, path: Optional[PathLike] = None, *, backup: bool = False) -> Path:
    """Save *build* (thin wrapper around :meth:`Build.save`)."""
    return build.save(path, backup=backup)


def serialize_build(build: Build, *, force: bool = False) -> str:
    """Serialize *build* to XML text.

    With ``force=False`` an unmodified document returns its original text.
    """
    return build.document.to_bytes(force=force).decode(build.document.encoding, "replace")


def save_build_file(build: Build, path: Optional[PathLike] = None, *,
                    backup: bool = False, atomic: bool = True) -> Path:
    """Write *build* to *path* atomically, optionally creating a ``.bak`` file."""
    return build.save(path, backup=backup, atomic=atomic)
