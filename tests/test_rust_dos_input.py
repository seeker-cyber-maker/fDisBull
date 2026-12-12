"""Input receipts separate submission, native delivery and guest action."""
import os

import pytest

from fdisbull.project import Project
from test_rust_dos_pointer import HELD


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_native_input_operations_and_drag(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "DRAG.COM"
    binary.write_bytes(HELD)
    with Project.create(tmp_path / "drag.fdb", binary, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True) as session:
            session.run(guest_ms=150)
            saved = session.save_state()
            button = session.mouse_down(74, 40)
            assert button["held"] and not button["delivered"]
            assert session.input_result(button["op"])["state"] == "pending"
            assert project.debug_runs()["runs"][0]["state"] == "paused"
            with pytest.raises(ValueError, match="operation"):
                session.input_result(button["op"] + 100)
            session.run(guest_ms=150)
            assert session.input_result(button["op"])["delivered"]
            assert project.debug_runs()["runs"][0]["state"] == "paused"
            assert session.memory("1000:0108", length=2)["hex"] == "0100"
            session.mouse_move(246, 152)
            up = session.mouse_up(button["lease"])
            assert up["consumed"] and not up["delivered"]
            session.run(guest_ms=150)
            assert session.input_result(up["op"])["delivered"]
            assert session.memory("1000:0108", length=2)["hex"] == "0000"
            mouse = session.status()["mouse"]
            assert (mouse["x"], mouse["y"], mouse["buttons"]) == (246, 76, 0)
            session.load_state(saved["artifact"])
            with pytest.raises(ValueError, match="expired"):
                session.input_result(up["op"])
            report = session.script({"format": "fdisbull-script-1", "backend": "rust-dos", "steps": [
                {"op": "keyboard.key-down", "key": "a", "as": "press"},
                {"op": "input-result", "operation": "$press.op", "as": "pending"},
                {"op": "assert", "value": "$pending.state", "equals": "pending"},
                {"op": "run", "guest_ms": 100},
                {"op": "keyboard.key-up", "lease": "$press.lease", "as": "release"},
                {"op": "run", "guest_ms": 100},
                {"op": "input-result", "operation": "$release.op", "as": "finished"},
                {"op": "assert", "value": "$finished.delivered", "equals": True},
            ]})
            assert report["ok"], report["error"]
