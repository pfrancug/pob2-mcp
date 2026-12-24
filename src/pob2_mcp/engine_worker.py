"""One hidden copy of Path of Building's calculation engine, in a process of its own.

Runs PoB's own files, unchanged, in the LuaJIT that ships with PoB, without a window
(``lua/headless.lua``) and serves the bridge's requests (``lua/bridge.lua``) over stdin and
stdout, one JSON object per line. ``engine.py`` starts and uses these. A worker reads PoB's
program files only and writes nothing; it ends when its stdin closes.

A worker starts without a build. The request ``worker_load`` (``xml``, ``name``, ``file``), which
the PoB on screen does not have, makes one the worker's own open build; without ``xml`` it
closes it.

    python -m pob2_mcp.engine_worker <PoB folder> <folder with bridge.lua>
"""

from __future__ import annotations

import ctypes
import faulthandler
import json
import os
import sys
from pathlib import Path
from typing import List, Optional

LUA_GLOBALSINDEX = -10002


def _lua_text(value: str) -> str:
    return '"' + "".join(c if c.isalnum() or c in " _-./:()" else "".join(f"\\{b:03d}" for b in c.encode("utf-8"))
                         for c in value) + '"'


class Lua:
    """The few calls into PoB's lua51.dll this needs."""

    def __init__(self, dll: Path) -> None:
        lua = self.lib = ctypes.CDLL(str(dll))
        state, text = ctypes.c_void_p, ctypes.c_char_p
        for name, result, args in (
            ("luaL_newstate", state, []), ("luaL_openlibs", None, [state]),
            ("luaL_loadstring", ctypes.c_int, [state, text]),
            ("lua_pcall", ctypes.c_int, [state, ctypes.c_int, ctypes.c_int, ctypes.c_int]),
            ("lua_getfield", None, [state, ctypes.c_int, text]),
            ("lua_pushlstring", None, [state, text, ctypes.c_size_t]),
            ("lua_tolstring", state, [state, ctypes.c_int, ctypes.POINTER(ctypes.c_size_t)]),
            ("lua_settop", None, [state, ctypes.c_int]),
        ):
            fn = getattr(lua, name)
            fn.restype, fn.argtypes = result, args
        self.state = lua.luaL_newstate()
        lua.luaL_openlibs(self.state)

    def _text(self) -> bytes:
        size = ctypes.c_size_t()
        at = self.lib.lua_tolstring(self.state, -1, ctypes.byref(size))
        out = ctypes.string_at(at, size.value) if at else b""
        self.lib.lua_settop(self.state, 0)
        return out

    def run(self, source: str) -> None:
        if (self.lib.luaL_loadstring(self.state, source.encode("utf-8"))
                or self.lib.lua_pcall(self.state, 0, 0, 0)):
            raise RuntimeError(self._text().decode("utf-8", "replace"))

    def serve(self, line: bytes) -> bytes:
        self.lib.lua_getfield(self.state, LUA_GLOBALSINDEX, b"pob2mcp_serve")
        self.lib.lua_pushlstring(self.state, line, len(line))
        if self.lib.lua_pcall(self.state, 1, 1, 0):
            raise RuntimeError(self._text().decode("utf-8", "replace"))
        return self._text()


def start(pob: Path, lua_dir: Path) -> Lua:
    """PoB's engine, started in this process (which moves into PoB's folder)."""
    os.chdir(pob)  # PoB opens its files by relative path
    if sys.platform == "win32":  # its DLLs need each other; the exe points this at its own folder
        ctypes.windll.kernel32.SetDllDirectoryW(str(pob))
    root = str(pob).replace("\\", "/")
    folder = pob / "Data" / "TimelessJewelData"
    jewels = "".join(f"{{{_lua_text(f.name)},{int(f.stat().st_mtime)}}}," for f in sorted(folder.glob("*.*"))
                     if f.suffix != ".lua") if folder.is_dir() else ""
    lua = Lua(pob / "lua51.dll")
    lua.run(f"pob2mcp_serve = assert(loadfile({_lua_text((lua_dir / 'headless.lua').as_posix())}))"
            f"({{ root = {_lua_text(root)}, bridge = {_lua_text((lua_dir / 'bridge.lua').as_posix())}, "
            f"jewels = {{{jewels}}} }})")
    return lua


def main(argv: Optional[List[str]] = None) -> int:
    pob, lua_dir = (Path(a) for a in (argv if argv is not None else sys.argv[1:])[:2])
    faulthandler.disable()  # LuaJIT raises its errors as Windows exceptions
    source, out = sys.stdin.buffer, sys.stdout.buffer

    def say(data: bytes) -> None:
        out.write(data)
        out.flush()

    try:
        lua = start(pob, lua_dir)
    except Exception as exc:  # noqa: BLE001 - whoever started this one reads why
        say(json.dumps({"ready": False, "error": str(exc)[:500]}).encode() + b"\n")
        return 1
    say(b'{"ready": true}\n')
    for line in source:
        if line.strip():
            say(lua.serve(line.rstrip(b"\r\n")) or b'{"ok": false, "error": "the worker gave no answer"}\n')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
