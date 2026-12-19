"""Frame pump: never breaks a request, can be switched off, targets only PoB."""

import sys

import pytest

from poblink_mcp import framepump
from poblink_mcp.live import Bridge


def test_switch_off(monkeypatch):
    monkeypatch.setenv(framepump.ENV_SWITCH, "0")
    pump = framepump.FramePump(49571)
    assert not pump.active
    assert pump.nudge(force=True) is False


def test_bridge_can_skip_pump():
    assert Bridge(frame_pump=False).pump is None
    assert Bridge(host="10.0.0.1").pump is None


def test_only_pob_executables():
    assert framepump._is_pob("Path of Building-PoE2.exe")
    assert framepump._is_pob("path of building.exe")
    assert not framepump._is_pob("python.exe")
    assert not framepump._is_pob("")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_no_window_for_non_pob_listener():
    import socket

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    try:
        port = server.getsockname()[1]
        assert framepump._listener_pids(port)  # this test process
        assert framepump.find_pob_window(port) is None
        pump = framepump.FramePump(port)
        assert pump.nudge(force=True) is False
        assert pump.nudges == 0
    finally:
        server.close()
