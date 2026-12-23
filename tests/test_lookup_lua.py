"""Small pure-Lua helpers of ``lua/lookup.lua``, run in the LuaJIT that ships with PoB.

Skipped where PoB is not installed (the DLL is only loaded, PoB is not started).
"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path

import pytest

LOOKUP = Path(__file__).resolve().parents[1] / "lua" / "lookup.lua"
DLL = Path(os.environ.get("APPDATA", "")) / "Path of Building Community (PoE2)" / "lua51.dll"


def _run_lua(source: str) -> str:
    """Run a Lua chunk that returns one string."""
    if not DLL.is_file():
        pytest.skip("PoB's lua51.dll is not installed")
    lua = ctypes.CDLL(str(DLL))
    lua.luaL_newstate.restype = ctypes.c_void_p
    lua.luaL_openlibs.argtypes = [ctypes.c_void_p]
    lua.luaL_loadstring.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lua.lua_pcall.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lua.lua_tolstring.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    lua.lua_tolstring.restype = ctypes.c_char_p
    lua.lua_close.argtypes = [ctypes.c_void_p]
    state = lua.luaL_newstate()
    try:
        lua.luaL_openlibs(state)
        failed = lua.luaL_loadstring(state, source.encode()) or lua.lua_pcall(state, 0, 1, 0)
        result = (lua.lua_tolstring(state, -1, None) or b"").decode()
        assert not failed, result
        return result
    finally:
        lua.lua_close(state)


def test_skill_type_names_for_a_set_and_for_a_list():
    source = LOOKUP.read_text(encoding="utf-8")
    start = source.index("local skillTypeNames")
    chunk = source[start:source.index("local function gemSummary")]
    out = _run_lua(
        'SkillType = { Attack = 1, Spell = 2, Area = 3, OR = 4 }\n' + chunk +
        # a skill's own types are a set; `#` counts it when the ids start at 1
        'local set = typeNames({ [1] = true, [2] = true, [3] = true })\n'
        'local list = typeNames({ 3, 1, 4 })\n'
        'return table.concat(set, ",") .. "|" .. table.concat(list, ",")\n'
    )
    assert out == "Area,Attack,Spell|Area,Attack,OR"
