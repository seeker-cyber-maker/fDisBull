"""Core Rust-DOS session adapter checks; the native test is opt-in."""

import base64
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from fdisbull.rust_dos_backend import RustDOSSession


class FakeProject:
    def __init__(self, game_dir, filename="LOOP.COM"):
        path = game_dir / filename
        self.path = game_dir / "project.fdb"
        self.image = path.read_bytes()
        self.meta = {
            "filename": filename,
            "format": "COM",
            "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        self._live_debuggers = []

    def version(self, value=None):
        return {"id": 1, "sha256": "a" * 64, "parent": None}

    def _document(self, version):
        return {
            "dos": {
                "load_segment": 0,
                "image_base": 0x100,
                "module_size": len(self.image),
                "relocations": [],
                "header_fields": {},
            }
        }

    def regions(self, version):
        from types import SimpleNamespace
        return [SimpleNamespace(start=0x100, data=self.image)]

    def disassembly(self, **kwargs):
        return {"instructions": [{"address": "0x100", "cs": 0, "size": 2,
                                  "context": "x86:16:little:cs=0000"}]}

    def _dos_parse_address(self, address, cs=None):
        return int(address, 16), 0


@pytest.fixture(name="local_session")
def local_session_fixture(tmp_path, monkeypatch):
    server = Path(__file__).parent / "fixtures" / "rust_dos_session_server.py"
    popen = subprocess.Popen
    def launch(arguments, **options):
        assert arguments[arguments.index("--debug-server") + 1] == "127.0.0.1:0"
        return popen([sys.executable, str(server)], **options)

    monkeypatch.setattr(subprocess, "Popen", launch)
    game = tmp_path / "game"
    game.mkdir()
    (game / "LOOP.COM").write_bytes(b"\xeb\xfe")
    project = FakeProject(game)
    session = RustDOSSession(project, sys.executable, game, boot_timeout_ms=5000)
    yield session
    if not session.closed:
        session.close()


def test_core_session_status_registers_memory_and_screen(local_session):
    session = local_session
    status = session.status()
    assert status["backend"] == "rust-dos"
    assert status["state"] == "paused"
    assert status["live"] is True
    caps = status["capabilities"]
    assert caps["protected_trace"]["source_site"] is False
    assert caps["runtime_ram"]["bindings"] == ["physical", "unpaged-linear"]
    assert caps["screenshot_transport"] == "rgb24"
    assert caps["screenshot_encodings"] == ["png", "png-indexed", "rgba-zstd"]
    assert caps["instruction_breakpoints"]["bit_operands"]["address_bits"] == [16, 32]
    assert caps["instruction_breakpoints"]["string_index32"] == {
        "view": "instruction", "address_bits": 32, "max_offset": 65535,
        "segment_override": False, "assisted_restart": False,
    }

    registers = session.registers()
    assert registers["cpu_mode"] == "real"
    assert registers["segments"]["cs"] == "1000"
    assert registers["instruction_pointer"] == "0100"
    assert registers["registers"]["ip"] == "0100"

    memory = session.memory("DS:0100", length=4)
    assert base64.b64decode(memory["data_base64"]) == b"\x00\x01\x02\x03"
    assert memory["hex"] == "00010203"

    assert session.keyboard_type("LOOP\r")["delivered"] is True
    assert "C:\\>" in session.screen_text()["text"]
    assert session.screenshot()["width"] == 640
    assert session.screenshot()["height"] == 400


def test_core_session_breakpoints_watchpoints_keyboard_and_mouse(local_session):
    session = local_session

    static = session.breakpoint("0100")
    assert static["address"] == "1000:0100"
    assert static["breakpoint_id"] == "1000:0100"
    assert static["project_address"] == "0x100"

    runtime = session.breakpoint(
        {"space": "segmented", "segment": "1000", "offset": "0200"}
    )
    assert runtime["breakpoint_id"] == "1000:0200"

    watch = session.watchpoint("0100", access="w", length=2)
    assert watch["watchpoint_id"] == "wp:1000:0100"
    assert watch["length"] == 2

    session.delete_breakpoint(static["breakpoint_id"])
    session.delete_breakpoint(runtime["breakpoint_id"])
    session.delete_watchpoint(watch["watchpoint_id"])

    pressed = session.keyboard_press("enter")
    assert pressed["key"] == "enter"
    assert pressed["delivered"] is True
    down = session.keyboard_key_down("a")
    assert down["key"] == "a"
    up = session.keyboard_key_up(down["lease"])
    assert up["consumed"] is True
    clicked = session.click(10, 20)
    assert clicked["delivered"] is True
    assert clicked["x"] == 10


def test_core_session_trace_and_state(local_session):
    session = local_session
    # This is the successful trace contract. The probe deadline tests
    # exercise a 20 ms budget with a controlled clock and socket.
    trace = session.trace(count=2)
    assert trace["kind"] == "trace"
    assert trace["metadata"]["event_count"] == 2
    state = session.save_state(max_bytes=1024)
    assert state["kind"] == "state"
    assert state["metadata"]["format"] == "rust-dos-native"
    assert base64.b64decode(state["data_base64"]) == b"STATE"
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE debug_runs (id TEXT PRIMARY KEY, version INTEGER)")
    db.execute(
        "CREATE TABLE debug_artifacts "
        "(id INTEGER PRIMARY KEY, run TEXT, kind TEXT, data BLOB, sha256 TEXT, metadata TEXT)"
    )
    db.execute("INSERT INTO debug_runs VALUES (?, ?)", (session.run_id, 1))
    db.execute(
        "INSERT INTO debug_artifacts VALUES (?, ?, ?, ?, ?, ?)",
        (5, session.run_id, "state", b"STATE", hashlib.sha256(b"STATE").hexdigest(), json.dumps(state["metadata"])),
    )
    session.project.db = db
    loaded = session.load_state(5)
    assert loaded["artifact"] == 5
    assert loaded["ok"] is True


def test_core_session_step_pause_run_and_close(local_session):
    session = local_session
    stepped = session.step()
    assert stepped["paused"] is True
    assert stepped["cs_ip"].endswith(":0103")

    paused = session.pause()
    assert paused["state"] == "paused"

    result = session.run(timeout_ms=25)
    assert result["backend"] == "rust-dos"
    assert result["fast_forward_effective"] is False
    assert result["outcome"] == "timeout"

    project = session.project
    assert session.close()["closed"] is True
    assert project._live_debuggers == []


@pytest.mark.skipif(
    not os.environ.get("RUST_DOS_BIN"),
    reason="set RUST_DOS_BIN to a built rust-dos executable",
)
def test_real_rust_dos_breakpoint_input_and_state(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    (game / "LOOP.COM").write_bytes(b"\xeb\xfe")
    project = FakeProject(game)
    session = RustDOSSession(
        project, os.environ["RUST_DOS_BIN"], game, boot_timeout_ms=45000
    )
    try:
        breakpoint = session.breakpoint("0100")
        assert breakpoint["address"].endswith(":0100")
        session.delete_breakpoint(breakpoint["breakpoint_id"])
        watch = session.watchpoint("0100", length=2)
        assert watch["watchpoint_id"].startswith("wp:")
        session.delete_watchpoint(watch["watchpoint_id"])
        assert session.keyboard_press("enter")["delivered"] is True
        assert session.click(10, 20)["delivered"] is True
        state = session.save_state(max_bytes=1024 * 1024)
        assert state["kind"] == "state"
        assert base64.b64decode(state["data_base64"])
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE debug_runs (id TEXT PRIMARY KEY, version INTEGER)")
        db.execute(
            "CREATE TABLE debug_artifacts "
            "(id INTEGER PRIMARY KEY, run TEXT, kind TEXT, data BLOB, sha256 TEXT, metadata TEXT)"
        )
        db.execute("INSERT INTO debug_runs VALUES (?, ?)", (session.run_id, 1))
        db.execute(
            "INSERT INTO debug_artifacts VALUES (?, ?, ?, ?, ?, ?)",
            (7, session.run_id, "state", base64.b64decode(state["data_base64"]), state["sha256"], json.dumps(state["metadata"])),
        )
        session.project.db = db
        loaded = session.load_state(7)
        assert loaded["artifact"] == 7
        trace = session.trace(count=4)
        assert trace["kind"] == "trace"
        assert trace["metadata"]["event_count"] == 4 and trace["metadata"]["complete"]
    finally:
        if not session.closed:
            session.close()


@pytest.mark.skipif(
    not os.environ.get("RUST_DOS_BIN"),
    reason="set RUST_DOS_BIN to a built rust-dos executable",
)
def test_real_rust_dos_session_starts_at_entry_and_closes(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    (game / "LOOP.COM").write_bytes(b"\xeb\xfe")
    project = FakeProject(game)
    session = RustDOSSession(
        project, os.environ["RUST_DOS_BIN"], game, boot_timeout_ms=45000
    )
    try:
        status = session.status()
        assert status["state"] == "paused"
        registers = session.registers()
        assert registers["cpu_mode"] == "real"
        assert registers["segments"]["cs"] != "F000"
        assert session.close()["closed"] is True
    finally:
        if not session.closed:
            session.close()
