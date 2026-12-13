"""Input receipts separate submission, native delivery and guest action."""
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_video import RustDOSVideoMixin
from test_rust_dos_pointer import HELD


# Keep sampling BX, CX and DX after the first press. The driver's current
# state is tested independently of the debugger's optional mouse fields.
DRAG = HELD.removesuffix(bytes.fromhex("ebf5")) + bytes.fromhex("890e0401 89160601 ebed")


@pytest.mark.parametrize("mouse", [None, {}, {"steering": False}, {"x": 0, "y": True, "buttons": False}])
def test_missing_native_pointer_data_stays_unknown(mouse):
    observation = RustDOSVideoMixin._pointer_observation({"mouse": mouse})
    assert observation["guest_xy"] is None and observation["buttons"] is None
    assert not observation["position_reported"] and not observation["buttons_reported"]
    zero = RustDOSVideoMixin._pointer_observation({"mouse": dict(x=0, y=0, buttons=0)})
    assert zero["guest_xy"] == [0, 0] and zero["buttons"] == 0


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
def test_native_input_operations_and_drag(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "DRAG.COM"
    binary.write_bytes(DRAG)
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
            assert session.memory("1000:0104", length=6)["hex"] == "4a0014000100"
            session.mouse_move(246, 152)
            up = session.mouse_up(button["lease"])
            assert up["consumed"] and not up["delivered"]
            session.run(guest_ms=150)
            assert session.input_result(up["op"])["delivered"]
            assert session.memory("1000:0104", length=6)["hex"] == "f6004c000000"
            status = session.status()
            mouse = status["mouse"]
            observation = status["pointer_observation"]
            assert observation["state_revision"] == status["state_seq"]
            if "x" in mouse:
                assert (mouse["x"], mouse["y"], mouse["buttons"]) == (246, 76, 0)
                assert observation["guest_xy"] == [246, 76] and observation["buttons"] == 0
            else:
                # 1.10.1 at 400c2ee7 overwrites this object with just steering.
                assert type(mouse.get("steering")) is bool and not ({"y", "buttons"} & mouse.keys())
                assert observation["guest_xy"] is None and observation["buttons"] is None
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
