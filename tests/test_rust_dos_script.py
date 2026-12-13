"""Saved Rust-DOS routes, validation, and failure cleanup."""
import json
import os
import time

import pytest

from fdisbull.debug_script import validate_script
from fdisbull.project import Project
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_backend import local_session_fixture as local_session_fixture


def route(*steps):
    return {"format": "fdisbull-script-1", "backend": "rust-dos", "steps": list(steps)}


def test_backend_specific_script_validation(local_session):
    with pytest.raises(ValueError, match="encoding"):
        validate_script(route({"op": "step"}, {"op": "screenshot", "encoding": "jpeg"}), session=local_session)
    validate_script(route({"op": "rewind-start"}, {"op": "rewind-record"}, {"op": "rewind"}))
    paced = route({"op": "step"}, {"op": "trace-until", "until": {"kind": "mnemonic", "equals": "nop"},
                                   "action": {"op": "keyboard.press", "key": "a", "gap_ms": 20}})
    validate_script(paced)
    with pytest.raises(ValueError, match="custom key gaps"):
        validate_script(paced, session=local_session)
    validate_script(route({"op": "screen-text"}, {"op": "run", "expect": "guest_exit"}))
    validate_script(route({"op": "step"}, {"op": "delta-status"}))
    with pytest.raises(ValueError, match="backend differs"):
        validate_script({**route({"op": "step"}), "backend": "wine-qemu"}, session=local_session)
    with pytest.raises(ValueError, match="Unsupported operation"):
        validate_script({"format": "fdisbull-script-1", "steps": [{"op": "screen-text"}]})


def test_script_deadline_blocks_dispatch_and_restores_access(local_session):
    probe = local_session.probe
    with probe.request_budget(time.monotonic() - 1):
        with pytest.raises(RustDOSProbeError, match="deadline"):
            local_session.step()
        assert local_session._paused_status()["paused"]
    assert local_session.registers()["ip"] == "0100"


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_native_saved_script_and_failed_input_cleanup(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "ROUTE.COM"
    # NOP, wait for a BIOS keystroke, then return its ASCII byte to DOS.
    path.write_bytes(bytes.fromhex("90 30 e4 cd 16 b4 4c cd 21"))
    database = tmp_path / "route.fdb"
    script = route(
        {"op": "step"},
        {"op": "registers", "as": "regs"},
        {"op": "assert", "value": "$regs.ip", "equals": "0101"},
        {"op": "keyboard.press", "key": "a"},
        {"op": "run", "expect": "guest_exit", "timeout_ms": 3000, "as": "exit"},
        {"op": "assert", "value": "$exit.status.stop.exit.code", "equals": 97},
        {"op": "screen-text"},
    )
    with Project.create(database, path, image="com") as project:
        saved = project.debug_save_script("route.json", script)
    with Project(database) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as session:
            result = session.script(script_id=saved["script_id"])
            assert result["ok"], result["error"]
            assert result["completed_steps"] == len(script["steps"])
            assert result["script_sha256"] == saved["sha256"]
            assert result["steps"][-1]["result"]["text"].strip()
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as session:
            with pytest.raises(ValueError, match="ranges|range"):
                session.script(route({"op": "step"}, {"op": "delta-start", "ranges": []}))
            assert session.registers()["ip"] == "0100"
            failed = session.script(route(
                {"op": "keyboard.key-down", "key": "a"},
                {"op": "assert", "value": 0, "equals": 1},
                {"op": "step"},
            ))
            assert not failed["ok"] and failed["completed_steps"] == 1
            assert failed["input_cleanup"]["closed"] and session.probe.returncode == 0
    with Project(database) as project:
        for report in (result, failed):
            output = tmp_path / (report["artifact"] + ".json")
            project.debug_export(report["artifact"], output)
            assert json.loads(output.read_bytes())["ok"] is report["ok"]


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_saved_route_rewinds_then_stops_before_a_jump(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "LOOP.COM"
    binary.write_bytes(bytes.fromhex("40 43 41 ebfb"))  # inc ax / inc bx / inc cx / jmp 100h
    database = tmp_path / "route.fdb"
    with Project.create(database, binary, image="com") as project:
        saved = project.debug_save_script("branch.json", route(
            {"op": "rewind-start", "max_steps": 3},
            {"op": "rewind-record", "count": 3},
            {"op": "rewind", "count": 2},
            {"op": "registers", "as": "restored"},
            {"op": "assert", "value": "$restored.ip", "equals": "0101"},
            {"op": "trace-until", "until": {"kind": "mnemonic", "equals": "jmp"},
             "max_steps": 2, "as": "stop", "action": {"op":"keyboard.press","key":"a"}},
            {"op": "assert", "value": "$stop.action.dispatch", "equals": "queued"},
            {"op": "assert", "value": "$stop.steps", "equals": 2},
            {"op": "registers", "as": "atjump"},
            {"op": "assert", "value": "$atjump.ip", "equals": "0103"},
            {"op": "rewind-status", "as": "history"},
            {"op": "assert", "value": "$history.valid", "equals": False},
        ))
    with Project(database) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True) as session:
            report = session.script(script_id=saved["script_id"])
            assert report["ok"], (report["error"], session.status()["stop"]["reason"])
            assert report["completed_steps"] == 12


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_dos_data_break_script_retains_native_stop(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "STORE.COM"
    binary.write_bytes(bytes.fromhex("c606070107 ebfe 00"))
    with Project.create(tmp_path / "store.fdb", binary, image="com") as p:
        with p.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos", deterministic=True) as d:
            saved = d.save_state()
            result = d.script(route(
                dict(op="breakpoint", address="1000:0107", access="w", **{"as": "point"}),
                {"op": "run", "as": "stop"},
                {"op": "assert", "value": "$stop.stop_reason.breakpoint_id", "equals": "$point.breakpoint_id"},
                {"op": "assert", "value": "$stop.outcome", "equals": "watchpoint"},
                {"op": "delete-breakpoint", "breakpoint_id": "$point.breakpoint_id"}))
            assert result["ok"], result["error"]
            d.load_state(saved["artifact"])
            d.watchpoint("1000:0107")
            stop = d.run(guest_ms=10)
            assert stop["outcome"] == stop["stop_reason"]["kind"] == "watchpoint"
