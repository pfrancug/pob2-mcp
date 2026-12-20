"""Write PyInstaller's Windows version resource for pob2-mcp.exe (``--version-file``).

The exe then carries its product name, version, description and publisher in its file
properties, like any other Windows program. Usage: ``python packaging/version_info.py OUT``.
"""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

TEMPLATE = """VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Piotr Francug'),
      StringStruct('FileDescription', 'pob2-mcp: Path of Building 2 for AI agents (MCP server)'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('InternalName', 'pob2-mcp'),
      StringStruct('LegalCopyright', 'Copyright (c) 2026 Piotr Francug. GPL-3.0-only.'),
      StringStruct('OriginalFilename', 'pob2-mcp.exe'),
      StringStruct('ProductName', 'pob2-mcp'),
      StringStruct('ProductVersion', '{version}'),
      StringStruct('Comments', 'https://github.com/pfrancug/pob2-mcp')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def main() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    parts = [int(p) for p in version.split(".")[:3]]
    nums = tuple(parts + [0] * (4 - len(parts)))
    Path(sys.argv[1]).write_text(TEMPLATE.format(nums=nums, version=version), encoding="utf-8")


if __name__ == "__main__":
    main()
