"""The hooks must survive PoB replacing Modules/Main.lua on every update."""

from __future__ import annotations

import pytest

from pob2_mcp import control

CLEAN = """#!/usr/bin/env lua
local main = { }

function main:OnFrame()
\tself.screenW, self.screenH = GetVirtualScreenSize()
\tDraw()
end

return main
"""

LEGACY = CLEAN.replace(
    "\tDraw()",
    "-- >>> PoE Builder frame hook (added by install.py; remove with `install.py uninstall`)\n"
    "\tif _G.PoeBuilderFrame then pcall(_G.PoeBuilderFrame) end\n\tDraw()",
).replace(
    "return main",
    "-- >>> PoE Builder bridge (added by install.py; remove with `install.py uninstall`)\n"
    'pcall(dofile, "C:/old/integration/pob_bridge.lua")\n'
    'pcall(dofile, "C:/old/plugin/pob2-plugin/main.lua")\n\nreturn main',
)

MANIFEST = '<PoBVersion>\n\t<Version branch="master" number="{}" platform="win32"/>\n</PoBVersion>\n'


@pytest.fixture()
def pob(tmp_path, monkeypatch):
    directory = tmp_path / "pob"
    (directory / "Modules").mkdir(parents=True)
    (directory / "Modules" / "Main.lua").write_text(CLEAN, encoding="utf-8")
    (directory / "manifest.xml").write_text(MANIFEST.format("0.26.0"), encoding="utf-8")
    monkeypatch.setattr(control, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(control, "STATE_FILE", tmp_path / "state" / "install-state.json")
    monkeypatch.setattr(control, "BACKUP_DIR", tmp_path / "state" / "backups")
    monkeypatch.setattr(control, "pob_processes", lambda: [])
    monkeypatch.setattr(control, "port_open", lambda *a, **k: False)
    return directory


def text(directory) -> str:
    return (directory / "Modules" / "Main.lua").read_text(encoding="utf-8")


def test_inject_adds_both_hooks_in_the_right_places(pob):
    result = control.inject(pob)
    assert result["changed"] and result["restart_needed"]
    body = text(pob)
    frame_at = body.index(control.FRAME_MARKER)
    assert frame_at > body.index(control.FRAME_ANCHOR)
    assert body[frame_at:].splitlines()[1] == control.FRAME_LINE
    load_at = body.index(control.MARKER)
    assert load_at < body.rindex("return main")
    assert control.BRIDGE.as_posix() in body and control.PLUGIN.as_posix() in body
    assert control.status(pob)["hooks_installed"]


def test_inject_is_idempotent(pob):
    control.inject(pob)
    first = text(pob)
    assert control.inject(pob)["changed"] is False
    assert text(pob) == first


def test_inject_repairs_a_file_replaced_by_an_update(pob):
    control.inject(pob)
    patched = text(pob)
    (pob / "Modules" / "Main.lua").write_text(CLEAN, encoding="utf-8")
    (pob / "manifest.xml").write_text(MANIFEST.format("0.27.0"), encoding="utf-8")
    status = control.status(pob)
    assert not status["hooks_installed"]
    assert "PoB updated from 0.26.0 to 0.27.0" in status["reason"]
    control.inject(pob)
    assert text(pob) == patched


def test_inject_replaces_hooks_written_under_the_old_name(pob):
    (pob / "Modules" / "Main.lua").write_text(LEGACY, encoding="utf-8")
    assert "older version" in control.status(pob)["reason"]
    result = control.inject(pob)
    assert result["replaced_old_hook_lines"] == 5
    body = text(pob)
    assert "PoeBuilder" not in body and "pob_bridge.lua" not in body
    assert control.hooks_present(body)


def test_detach_restores_the_clean_file(pob):
    control.inject(pob)
    assert control.detach(pob)["removed_lines"] == 5
    assert text(pob) == CLEAN
    assert control.detach(pob)["removed_lines"] == 0
    assert control.status(pob)["reason"].startswith("detached")


def test_inject_refuses_an_unknown_layout(pob):
    (pob / "Modules" / "Main.lua").write_text("return main\n", encoding="utf-8")
    with pytest.raises(RuntimeError):
        control.inject(pob)
    assert text(pob) == "return main\n"


def test_installed_version_reads_the_manifest(pob):
    assert control.installed_version(pob) == {"version": "0.26.0", "branch": "master"}
    assert control.version(pob, check_latest=False)["installed"] == "0.26.0"


def test_auto_reinject_skips_a_deliberate_detach(monkeypatch):
    from pob2_mcp import control

    monkeypatch.setattr(control, "_read_state", lambda: {"hooks": False})
    monkeypatch.setattr(control, "inject", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("injected")))
    assert control.auto_reinject() is None


def test_auto_reinject_restores_hooks_wiped_by_an_update(monkeypatch):
    from pob2_mcp import control

    calls = []
    monkeypatch.setattr(control, "_read_state", lambda: {"hooks": True, "pob_version": "0.26.0"})
    monkeypatch.setattr(control, "status", lambda *_a: {"hooks_installed": False, "pob_version": "0.27.0"})
    monkeypatch.setattr(control, "inject", lambda *_a: calls.append(1) or {"changed": True})
    monkeypatch.setattr(control, "pob_processes", lambda: [123])
    result = control.auto_reinject()
    assert calls == [1] and result["restart_needed"] and "0.27.0" in result["message"]


def test_bridge_version_text_flags_a_mismatch_plainly():
    assert "Restart PoB" in control.bridge_version_text("1.24", "1.23")
    assert control.bridge_version_text("1.24", "1.24") == "Bridge 1.24 (running in PoB)"
    assert "not connected" in control.bridge_version_text("1.24", None)
    assert control.bridge_version_text(None, None) == "Bridge version unknown"


POBLINK = CLEAN.replace(
    "\tDraw()",
    "-- >>> PoBLink frame hook (added by poblink; remove with `poblink detach`)\n"
    "\tif _G.PobLinkFrame then pcall(_G.PobLinkFrame) end\n\tDraw()",
).replace(
    "return main",
    "-- >>> PoBLink bridge (added by poblink; remove with `poblink detach`)\n"
    'pcall(dofile, "C:/Users/x/AppData/Local/PoBLink/lua/bridge.lua")\n'
    'pcall(dofile, "C:/Users/x/AppData/Local/PoBLink/lua/plugin/main.lua")\n\nreturn main',
)


def test_inject_replaces_hooks_written_by_poblink(pob):
    (pob / "Modules" / "Main.lua").write_text(POBLINK, encoding="utf-8")
    result = control.inject(pob)
    assert result["replaced_old_hook_lines"] == 5
    body = text(pob)
    assert "PoBLink" not in body and "PobLinkFrame" not in body
    assert control.hooks_present(body)


def test_settings_of_the_old_install_are_carried_over_once(tmp_path):
    old, new = tmp_path / "PoBLink", tmp_path / "pob2-mcp"
    (old / ".state").mkdir(parents=True)
    (old / ".state" / "app-settings.json").write_text('{"auto_update": true}', encoding="utf-8")
    control._adopt_legacy_state(old, new)
    assert (new / ".state" / "app-settings.json").read_text(encoding="utf-8") == '{"auto_update": true}'
    (old / ".state" / "app-settings.json").write_text("{}", encoding="utf-8")
    control._adopt_legacy_state(old, new)  # never again once the new folder has its own
    assert (new / ".state" / "app-settings.json").read_text(encoding="utf-8") == '{"auto_update": true}'
