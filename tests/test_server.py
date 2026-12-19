"""The MCP server's tool list and argument passing (no PoB needed)."""

from __future__ import annotations

import asyncio

from poblink_mcp import server

LOOKUPS = {"find_gems", "gem_info", "find_uniques", "find_mods", "find_passives", "passive_path"}


def _tool_names():
    return {tool.name for tool in asyncio.run(server.mcp.list_tools())}


def test_lookup_tools_are_registered():
    assert LOOKUPS <= _tool_names()


def test_lookups_send_only_given_arguments(monkeypatch):
    sent = {}

    def fake_request(command, timeout=20.0, **params):
        sent.update(command=command, **params)
        return {"total": 0, "gems": []}

    monkeypatch.setattr(server, "_request", fake_request)
    assert server.find_gems("cold", limit=5) == {"total": 0, "gems": []}
    assert sent == {"command": "look_gems", "query": "cold", "in_description": False, "limit": 5}


def test_bridge_unreachable_is_reported_not_raised(monkeypatch):
    from poblink_mcp.live import BridgeClosedError

    def closed(*_args, **_kwargs):
        raise BridgeClosedError("closed")

    monkeypatch.setattr(server, "_request", closed)
    assert "not reachable" in server.find_passives("life")["error"]


def test_config_values_are_checked_against_pob_options():
    import pytest

    tick = {"var": "conditionMoving", "type": "check"}
    assert server._config_value(tick, "yes") is True
    assert server._config_value(tick, False) is False
    with pytest.raises(ValueError):
        server._config_value(tick, "maybe")
    boss = {"var": "enemyIsBoss", "type": "list",
            "options": [{"value": "None", "label": "No"}, {"value": "Uber", "label": "Uber Pinnacle Boss"}]}
    assert server._config_value(boss, "uber pinnacle boss") == "Uber"
    assert server._config_value(boss, "Uber") == "Uber"
    with pytest.raises(ValueError, match="choose one of"):
        server._config_value(boss, "banana")
    assert server._config_value({"var": "x", "type": "count"}, "84") == 84


def test_undo_steps_are_kept_newest_last(tmp_path, monkeypatch):
    from poblink_mcp import undo

    monkeypatch.setattr(undo, "UNDO_DIR", tmp_path / "undo")
    monkeypatch.setattr(undo, "KEEP", 3)
    assert undo.peek() is None
    for n in range(5):
        undo.push(f"<x{n}/>", file="a.xml", name="a", changes=[n])
    assert undo.count() == 3
    assert undo.peek()["xml"] == "<x4/>"
    undo.pop()
    assert undo.peek()["changes"] == [3]


def test_rate_limit_wait_reads_pobs_message(monkeypatch):
    import time

    slept = []
    monkeypatch.setattr(time, "sleep", lambda s: slept.append(s))
    assert server._wait_out_rate_limit({"status": "Requests are being sent too fast, try again in 5 seconds."})
    assert slept == [6]
    assert not server._wait_out_rate_limit({"status": "Character list successfully retrieved."})


def test_character_tools_are_registered():
    assert {"character_login", "list_characters", "import_character"} <= _tool_names()


def test_add_to_claude_writes_desktop_config(tmp_path, monkeypatch):
    import json
    from poblink_mcp import agents

    desktop = tmp_path / "Roaming" / "Claude"
    desktop.mkdir(parents=True)
    config = desktop / "claude_desktop_config.json"
    config.write_text(json.dumps({"mcpServers": {
        "pob": {"command": "python.exe", "args": ["-m", "pob_mcp", "serve"]},
        "other": {"command": "x"}}, "keep": 1}), encoding="utf-8")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setattr(agents.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(agents, "_find_claude_cli", lambda: None)

    result = agents.add_to_claude("http://127.0.0.1:49572/mcp")

    data = json.loads(config.read_text(encoding="utf-8"))
    assert data["keep"] == 1 and "other" in data["mcpServers"]
    assert "pob" not in data["mcpServers"]
    assert data["mcpServers"]["poblink"]["args"][-1] == "serve"
    assert (desktop / "claude_desktop_config.json.poblink.bak").exists()
    assert "Claude Desktop: added" in result["message"]
    assert "Claude Code: not installed" in result["message"]


def test_evaluate_many_sends_trials_and_reports_only_changes(monkeypatch):
    seen = {}

    class FakeBridge:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return "<xml/>"

    class FakeWhatIf:
        def __init__(self, xml, fields=None, bridge=None, config=None):
            seen.update(fields=fields, config=config)
            self.base = {"Life": 100.0, "TotalDPS": 10.0}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def eval(self, trials, dedupe=False):
            seen.update(trials=trials, dedupe=dedupe)
            return [{"ok": True, "out": {"Life": 100.0, "TotalDPS": 15.0}},
                    {"ok": False, "error": "no node"},
                    {"ok": True, "out": {"Life": 120.0, "TotalDPS": 30.0}, "same_as": 1}]

    monkeypatch.setattr(server, "Bridge", FakeBridge)
    monkeypatch.setattr(server, "WhatIf", FakeWhatIf)
    out = server.evaluate_many(
        [{"name": "a", "allocate": ["5"]}, {"allocate": [9], "attributes": {"9": "int"}},
         {"deallocate": [3]}], fields=["Life", "TotalDPS"], sort_by="TotalDPS")
    assert "error" not in out, out
    assert seen["trials"] == [{"add": [5]}, {"add": [9], "attributes": {"9": "Intelligence"}},
                              {"remove": [3]}]
    assert seen["dedupe"] is True and seen["fields"] == ["Life", "TotalDPS"]
    assert [row["index"] for row in out["results"]] == [3, 1, 2]
    assert out["results"][1]["change"] == {"TotalDPS": {"after": 15.0, "change": 5.0}}
    assert out["results"][0]["same_as"] == 1
    assert out["results"][2] == {"index": 2, "ok": False, "error": "no node"}


def test_evaluate_many_rejects_bad_trials():
    assert "unknown key" in server.evaluate_many([{"alocate": [1]}])["error"]
    assert "changes nothing" in server.evaluate_many([{"name": "x"}])["error"]
    assert "at least one" in server.evaluate_many([])["error"]
    assert "at most" in server.evaluate_many([{"allocate": [1]}] * 1001)["error"]
