"""Tests for the live-PoB client (:mod:`pob2_mcp.live`, :mod:`pob2_mcp.live_edit`).

The real bridge belongs to the plugin/API side; these tests run the same
line-JSON protocol from a fake socket server so the typed failures and the
read -> edit -> write -> save flow can be exercised without PoB running.
The proof against the real PoB is the CLI transcript in
docs/api.md ("Live PoB bridge"), not this file.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

import pytest

from pob2_mcp import live_edit
from pob2_mcp.api import Build
from pob2_mcp.exceptions import EditError
from pob2_mcp.live import (
    Bridge,
    BridgeCommandError,
    BridgeNotLoadedError,
    BridgeTimeoutError,
    BuildNotSavedError,
    LiveSession,
    LiveVerifyError,
    NoBuildOpenError,
    PoBNotRunningError,
    backup_build_file,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
BASELINE = FIXTURES / "build01-real.xml"


# ---------------------------------------------------------------------------
# a fake bridge: one JSON object per line, exactly like integration/pob_bridge.lua
# ---------------------------------------------------------------------------
class FakePoB:
    """Tiny in-process bridge with a mutable build document."""

    def __init__(self, xml: str, *, build_file: Path | None = None) -> None:
        self.xml = xml
        self.build_file = build_file
        self.open = True
        self.apply_writes = True          # set False to simulate a lying PoB
        self.answer_read = True           # False -> never reply to read
        self.answer_ping = True           # False -> accept and stay silent
        self.calls: list[str] = []
        self.saved_after = 0
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self._sock.settimeout(0.2)
        self.port = self._sock.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    # -- lifecycle -----------------------------------------------------
    def __enter__(self) -> "FakePoB":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        self._sock.close()

    # -- protocol ------------------------------------------------------
    def _info(self) -> dict:
        if not self.open:
            return {"open": False, "reason": "no BUILD mode"}
        build = Build.loads(self.xml)
        return {
            "open": True,
            "file": str(self.build_file) if self.build_file else None,
            "name": "fake build",
            "level": build.meta.level,
            "class": build.meta.class_name,
            "ascendancy": build.meta.ascendancy,
            "dirty": False,
            "sections": 10,
        }

    def _handle(self, request: dict) -> dict:
        cmd = request.get("cmd")
        self.calls.append(cmd)
        if cmd == "ping":
            if not self.answer_ping:
                return None  # type: ignore[return-value]
            return {"app": "fake", "bridge": "test"}
        if cmd == "info":
            return self._info()
        if cmd == "read":
            if not self.open:
                return {"error": "no build is open in PoB"}
            return {"xml": self.xml, "bytes": len(self.xml.encode())}
        if cmd == "write":
            if not self.open:
                return {"error": "no build is open in PoB"}
            if self.apply_writes:
                self.xml = request["xml"]
            return {"queued": True}
        if cmd == "save":
            if self.build_file is None:
                return {"error": "build has never been saved; use Save As in PoB"}
            self.build_file.write_text(self.xml, encoding="utf-8")
            self.saved_after += 1
            return {"saved": str(self.build_file), "size": self.build_file.stat().st_size}
        return {"error": f"unknown cmd: {cmd}"}

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn: socket.socket) -> None:
        with conn:
            buffer = b""
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(65536)
                except OSError:
                    return
                if not chunk:
                    return
                buffer += chunk
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    if not line.strip():
                        continue
                    request = json.loads(line)
                    if request.get("cmd") == "read" and not self.answer_read:
                        continue
                    reply = self._handle(request)
                    if reply is None:
                        continue
                    payload = {"id": request.get("id"), "ok": "error" not in reply, **reply}
                    conn.sendall(json.dumps(payload).encode() + b"\n")


@pytest.fixture
def baseline_xml() -> str:
    return BASELINE.read_text(encoding="utf-8")


def _bridge(fake: FakePoB, **kwargs) -> Bridge:
    return Bridge(port=fake.port, timeout=kwargs.pop("timeout", 3.0), **kwargs)


# ---------------------------------------------------------------------------
# transport and typed failures
# ---------------------------------------------------------------------------
def test_ping_and_info_round_trip(baseline_xml):
    with FakePoB(baseline_xml) as fake:
        bridge = _bridge(fake)
        try:
            assert bridge.ping()["ok"] is True
            info = LiveSession(bridge).info()
            assert info.open and info.file is None
            assert info.class_name and info.level
        finally:
            bridge.close()


def test_connection_refused_says_not_running(monkeypatch):
    """Nothing listening + no PoB process -> PoBNotRunningError."""
    monkeypatch.setattr("pob2_mcp.live.find_pob_processes", lambda: [])
    idle = socket.socket()
    idle.bind(("127.0.0.1", 0))
    port = idle.getsockname()[1]
    idle.close()

    bridge = Bridge(port=port, timeout=1.0, connect_timeout=1.0)
    with pytest.raises(PoBNotRunningError) as excinfo:
        bridge.ping()
    assert "not running" in str(excinfo.value)
    assert excinfo.value.exit_code == 1


def test_connection_refused_says_bridge_not_loaded(monkeypatch):
    """Nothing listening but PoB is running -> BridgeNotLoadedError, not 'not running'."""
    monkeypatch.setattr(
        "pob2_mcp.live.find_pob_processes", lambda: [(4321, "PathOfBuilding-PoE2.exe")]
    )
    idle = socket.socket()
    idle.bind(("127.0.0.1", 0))
    port = idle.getsockname()[1]
    idle.close()

    bridge = Bridge(port=port, timeout=1.0, connect_timeout=1.0)
    with pytest.raises(BridgeNotLoadedError) as excinfo:
        bridge.ping()
    assert "4321" in str(excinfo.value)
    assert "not loaded" in str(excinfo.value)


def test_silent_port_is_bridge_not_loaded():
    """Something accepts TCP but never speaks the protocol."""
    with FakePoB("<PathOfBuilding2/>") as fake:
        fake.answer_ping = False
        bridge = Bridge(port=fake.port, timeout=0.5)
        with pytest.raises(BridgeNotLoadedError):
            bridge.ping()
        bridge.close()


def test_timeout_after_handshake(baseline_xml):
    """Handshake ok, then the command is never answered -> BridgeTimeoutError."""
    with FakePoB(baseline_xml) as fake:
        fake.answer_read = False
        bridge = _bridge(fake, timeout=0.7)
        try:
            bridge.ping()
            with pytest.raises(BridgeTimeoutError) as excinfo:
                bridge.read()
            assert "read" in str(excinfo.value)
        finally:
            bridge.close()


def test_no_build_open_is_typed():
    with FakePoB("<PathOfBuilding2/>") as fake:
        fake.open = False
        bridge = _bridge(fake)
        session = LiveSession(bridge)
        try:
            with pytest.raises(NoBuildOpenError):
                session.info()
            with pytest.raises(NoBuildOpenError):
                session.read_xml()
        finally:
            bridge.close()


def test_unsaved_build_is_typed(baseline_xml):
    with FakePoB(baseline_xml, build_file=None) as fake:
        bridge = _bridge(fake)
        session = LiveSession(bridge)
        try:
            with pytest.raises(BuildNotSavedError):
                session.save(backup=False)
        finally:
            bridge.close()


def test_refused_command_is_typed():
    with FakePoB("<PathOfBuilding2/>") as fake:
        bridge = _bridge(fake)
        try:
            with pytest.raises(BridgeCommandError) as excinfo:
                bridge.request("nonsense")
            assert excinfo.value.command == "nonsense"
            assert excinfo.value.exit_code == 5
        finally:
            bridge.close()


# ---------------------------------------------------------------------------
# the editing flow
# ---------------------------------------------------------------------------
def _edit_everything(xml: str) -> Build:
    build = Build.loads(xml)
    live_edit.set_level(build, 88)
    live_edit.set_class(build, "Ranger")
    live_edit.set_config(build, "enemyIsBoss", "Boss")
    live_edit.set_item(
        build,
        "Helmet",
        "Rarity: Rare\nViper Crest\nFreebooter Hat\n--------\nItem Level: 80\n--------\n"
        "+92 to maximum Life\n--------\n",
    )
    return build


def test_edit_flow_writes_saves_and_backs_up(baseline_xml, tmp_path, monkeypatch):
    build_file = tmp_path / "build #01.xml"
    build_file.write_text(baseline_xml, encoding="utf-8")
    backups = tmp_path / "backups"
    monkeypatch.setattr("pob2_mcp.live.BACKUP_DIR", backups)

    with FakePoB(baseline_xml, build_file=build_file) as fake:
        bridge = _bridge(fake)
        session = LiveSession(bridge)
        try:
            edited = _edit_everything(session.read_xml())
            result = session.push(
                edited,
                save=True,
                backup=True,
                expect=live_edit.fingerprint(edited),
                expect_fields=("level", "class", "config_inputs", "items", "slots"),
            )
        finally:
            bridge.close()

    assert result.info_after.level == 88
    assert result.backup is not None and Path(result.backup).exists()
    on_disk = build_file.read_text(encoding="utf-8")
    assert 'level="88"' in on_disk
    assert "Viper Crest" in on_disk
    assert 'name="enemyIsBoss"' in on_disk


def test_backup_is_byte_identical(baseline_xml, tmp_path):
    build_file = tmp_path / "build.xml"
    build_file.write_text(baseline_xml, encoding="utf-8")
    made = backup_build_file(build_file, backup_dir=tmp_path / "bak")
    assert made.read_bytes() == build_file.read_bytes()


def test_lying_pob_raises_verify_error(baseline_xml, tmp_path, monkeypatch):
    """PoB accepts the write but keeps the old document -> LiveVerifyError, no save."""
    build_file = tmp_path / "build.xml"
    build_file.write_text(baseline_xml, encoding="utf-8")
    monkeypatch.setattr("pob2_mcp.live.BACKUP_DIR", tmp_path / "backups")
    before = build_file.read_bytes()

    with FakePoB(baseline_xml, build_file=build_file) as fake:
        fake.apply_writes = False
        bridge = _bridge(fake)
        session = LiveSession(bridge)
        try:
            edited = Build.loads(session.read_xml())
            live_edit.set_level(edited, 77)
            with pytest.raises(LiveVerifyError):
                session.push(edited, save=True, settle=1)
        finally:
            bridge.close()
    assert build_file.read_bytes() == before  # nothing was saved
    assert "save" not in fake.calls


def test_save_detects_untouched_file(baseline_xml, tmp_path):
    build_file = tmp_path / "build.xml"
    build_file.write_text(baseline_xml, encoding="utf-8")

    class LyingSave(FakePoB):
        def _handle(self, request):
            if request.get("cmd") == "save":
                return {"saved": str(build_file), "size": build_file.stat().st_size}
            return super()._handle(request)

    with LyingSave(baseline_xml, build_file=build_file) as fake:
        bridge = _bridge(fake)
        try:
            with pytest.raises(LiveVerifyError) as excinfo:
                LiveSession(bridge).save(backup=False)
            assert "not touched" in str(excinfo.value)
        finally:
            bridge.close()


# ---------------------------------------------------------------------------
# pure edit helpers
# ---------------------------------------------------------------------------
def test_set_level_pins_auto_mode(baseline_xml):
    build = Build.loads(baseline_xml)
    summary = live_edit.set_level(build, 90)
    assert summary["new"] == 90
    assert build.meta.level == 90
    assert build.meta.character_level_auto_mode is False
    with pytest.raises(EditError):
        live_edit.set_level(build, 0)


def test_set_class_syncs_spec(baseline_xml):
    build = Build.loads(baseline_xml)
    live_edit.set_class(build, "witch")
    spec = build.tree.specs[0]
    assert build.meta.class_name == "Witch"
    assert spec.get("classId") == "1"
    assert spec.get("classInternalId") == "1"
    with pytest.raises(EditError):
        live_edit.set_class(build, "Necromancer")


def test_set_ascendancy_requires_matching_class(baseline_xml):
    build = Build.loads(baseline_xml)
    live_edit.set_class(build, "Ranger", ascendancy="Deadeye")
    assert build.meta.ascendancy == "Deadeye"
    with pytest.raises(EditError):
        live_edit.set_ascendancy(build, "Stormweaver")  # Sorceress only


def test_set_config_writes_input_not_placeholder(baseline_xml):
    build = Build.loads(baseline_xml)
    live_edit.set_config(build, "enemyIsBoss", "Boss")
    element = live_edit._find_input(live_edit.active_config_set(build), "enemyIsBoss")
    assert element is not None and element.get("string") == "Boss"
    live_edit.set_config(build, "skill_number", 3)
    assert live_edit.config_inputs(build)["skill_number"] == 3
    assert 'name="enemyIsBoss"' in build.to_xml()


def test_parse_config_value_types():
    assert live_edit.parse_config_value("84") == 84
    assert live_edit.parse_config_value("1.5") == 1.5
    assert live_edit.parse_config_value("true") is True
    assert live_edit.parse_config_value("Boss") == "Boss"


def test_set_item_replaces_in_place_and_validates(baseline_xml):
    build = Build.loads(baseline_xml)
    first = live_edit.set_item(build, "Helmet", "Rarity: Rare\nA\nIron Helm\n--------\nItem Level: 5\n--------\n")
    second = live_edit.set_item(build, "Helmet", "Rarity: Rare\nB\nIron Helm\n--------\nItem Level: 6\n--------\n")
    assert first["slot"] == second["slot"] == "Helmet"
    assert build.items.get_item("Helmet").name == "B"
    helm_items = [item for item in build.items.items() if item.name == "B"]
    assert len(helm_items) == 1, "replacing must not leave an orphan item behind"
    with pytest.raises(EditError):
        live_edit.set_item(build, "Nope", "Rarity: Rare\nA\nIron Helm\n")
    with pytest.raises(EditError):
        live_edit.set_item(build, "Helmet", "no rarity line here")


def test_remove_item(baseline_xml):
    build = Build.loads(baseline_xml)
    live_edit.set_item(build, "Boots", "Rarity: Rare\nA\nIron Greaves\n--------\nItem Level: 5\n--------\n")
    assert build.items.get_item("Boots") is not None
    summary = live_edit.remove_item(build, "Boots")
    assert summary["new"] == "empty"
    assert build.items.get_item("Boots") is None


def test_fingerprint_is_stable_across_round_trip(baseline_xml):
    build = Build.loads(baseline_xml)
    first = live_edit.fingerprint(build)
    again = live_edit.fingerprint(Build.loads(build.to_xml()))
    assert first == again
    assert set(first) >= {"level", "class", "config_inputs", "items", "slots", "nodes"}


def test_the_order_of_passives_is_no_difference(minimal_xml):
    from pob2_mcp.api import Build
    from pob2_mcp.live_edit import fingerprint

    one, two = Build.loads(minimal_xml), Build.loads(minimal_xml)
    for build, nodes in ((one, (901, 902)), (two, (902, 901))):
        for node in nodes:
            build.allocate(node)
    assert one.tree.nodes() != two.tree.nodes() and fingerprint(one) == fingerprint(two)


def test_the_key_is_made_once_and_sent_only_first(baseline_xml, monkeypatch):
    from pob2_mcp import live
    sent = []
    with FakePoB(baseline_xml) as fake:
        real = fake._handle
        monkeypatch.setattr(fake, "_handle", lambda request: sent.append(request.get("key")) or real(request))
        for _ in range(2):
            with _bridge(fake) as bridge:
                bridge.info()
    key = live.KEY_FILE.read_text(encoding="ascii")
    assert len(key) == 64 and sent == [key, None, key, None]


def test_a_damaged_key_file_is_replaced():
    from pob2_mcp import live
    live.KEY_FILE.parent.mkdir(parents=True)
    live.KEY_FILE.write_bytes(b"\xff\xfe broken")
    key = live.bridge_key()
    assert len(key) == 64 and live.bridge_key() == key
    assert [p.name for p in live.KEY_FILE.parent.iterdir()] == ["bridge-key"]


def test_a_key_that_cannot_be_written_is_a_plain_error(baseline_xml, monkeypatch, tmp_path):
    from pob2_mcp import live
    (tmp_path / "file").write_text("x")
    monkeypatch.setattr(live, "KEY_FILE", tmp_path / "file" / "bridge-key")
    with FakePoB(baseline_xml) as fake, pytest.raises(live.LiveError, match="key for the connection"):
        _bridge(fake).ping()
