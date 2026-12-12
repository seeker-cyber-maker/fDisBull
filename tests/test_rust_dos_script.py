"""Saved Rust-DOS routes, validation, and failure cleanup."""
import json
import os
import time

import pytest

from fdisbull.debug_script import validate_script
from fdisbull.project import Project
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_backend import local_session


def route(*steps):
    return {"format": "fdisbull-script-1", "backend": "rust-dos", "steps": list(steps)}


def test_backend_specific_script_validation(local_session):
    validate_script(route({"op": "screen-text"}, {"op": "run", "expect": "guest_exit"}))
    with pytest.raises(ValueError, match="Unsupported operation"):
        validate_script(route({"op": "step"}, {"op": "rewind-start"}))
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
            with pytest.raises(ValueError, match="Unsupported operation"):
                session.script(route({"op": "step"}, {"op": "rewind-start"}))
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
