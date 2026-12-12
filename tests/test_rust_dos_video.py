"""Agent-facing pixel observations and evidence-bound VGA actions."""
import hashlib
import os

import pytest

from fdisbull.debug_script import validate_script
from fdisbull.project import Project
from fdisbull.rust_dos_probe import RustDOSProbeError
from fdisbull.scenes import SceneError
from test_rust_dos_backend import local_session_fixture as local_session_fixture
from test_rust_dos_history import session_server_fixture as session_server_fixture, target
from test_rust_dos_pointer import PAD


def test_checked_frames_and_invalid_points(local_session, monkeypatch):
    session = local_session
    meta = session.frame_probe([[0, 0], [639, 399]])
    assert meta["samples"] == [{"x": 0, "y": 0, "rgb": [0, 0, 0]},
                               {"x": 639, "y": 399, "rgb": [0, 0, 0]}]
    assert session.frame_probe([])["frame_id"] == meta["frame_id"]
    for points in ([[640, 0]], [[True, 2]], [[0, -1]], [[0, 0]] * 4097):
        with pytest.raises(ValueError):
            session.frame_probe(points)
    with pytest.raises(ValueError, match="outside"):
        session.click(640, 10)
    with pytest.raises(ValueError, match="mode_id"):
        session.click(10, 10, mode_id=meta["mode_id"] + 1)
    session.step()
    with pytest.raises(ValueError, match="frame_id"):
        session.click(10, 10, frame_id=meta["frame_id"])
    raw = session.probe.frame_rgb
    monkeypatch.setattr(session.probe, "frame_rgb", lambda **kw: raw(**kw)[:-1])
    with pytest.raises(RustDOSProbeError, match="frame length"):
        session.frame_probe([])


def test_mouse_ownership_and_restore(local_session, monkeypatch):
    session = local_session
    lease = session.mouse_down(10, 20)["lease"]
    with pytest.raises(ValueError, match="lease"):
        session.click(10, 20)
    with pytest.raises(ValueError, match="mouse"):
        session.save_state()
    assert session.mouse_move(30, 40)["delivered"]
    assert session.mouse_up(lease)["consumed"]
    with pytest.raises(ValueError, match="lease"):
        session.mouse_up(lease)
    mouse = session.probe.mouse

    def changed(*args, **kw):
        session.step()
        return mouse(*args, **kw)

    monkeypatch.setattr(session.probe, "mouse", changed)
    with pytest.raises(ValueError, match="changed"):
        session.mouse_down(0, 0)
    assert not session.closed


def test_mouse_failure_cleanup_and_search_script(tmp_path, fixture_server):
    binary = target(tmp_path)
    with Project.create(tmp_path / "guard.fdb", binary, image="com") as project:
        with project.debugger(fixture_server, binary.parent, backend="rust-dos") as session:
            script = {"format": "fdisbull-script-1", "backend": "rust-dos", "steps": [
                {"op": "memory-snapshot", "address": "0x10100", "length": 3, "task_id": "loop"},
                {"op": "mouse.down", "x": 20, "y": 12, "as": "press"},
                {"op": "mouse.move", "x": 40, "y": 12},
                {"op": "mouse.up", "lease": "$press.lease"},
            ]}
            validate_script(script)
            assert session.script(script)["ok"]
            state = session.save_state()
            lease = session.mouse_down(30, 50)["lease"]
            session.load_state(state["artifact"])
            with pytest.raises(ValueError, match="lease"):
                session.mouse_up(lease)
            script["steps"][-1]["lease"] = "invalid"
            report = session.script(script)
            assert not report["ok"] and report["completed_steps"] == 3
            assert report["input_cleanup"]["closed"] and session.probe.returncode == 0


def _pad_scene(frame):
    def pixels(rgb):
        return {"pixels": {"samples": [{"x": 74, "y": 40, "rgb": rgb}], "tolerance": 10}}

    empty = pixels([0, 0, 0])
    context = {"state": "blank drawing pad", "triggers": ["VGA mode set"]}
    return dict(format="fdisbull-scene-1", reference=frame["artifact"],
                width=640, height=400, mode_id=frame["metadata"]["mode_id"],
                context=context, match=empty, objects=[dict(
                    name="dot", context=context, area={"rect": [72, 38, 78, 44]}, point=[74, 40],
                    visible=empty, ready=empty, enabled=empty, action={"kind": "click"},
                    outcome={"all": [pixels([170, 0, 0]), {"memory": {
                        "address": "1000:0102", "length": 6, "hex": "01004a001400"}}]},
                )])


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
@pytest.mark.parametrize("deterministic", [False, True])
def test_native_named_scene_and_frame_bound_click(tmp_path, deterministic):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "PAD.COM"
    binary.write_bytes(PAD)
    database = tmp_path / "pad.fdb"
    with Project.create(database, binary, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos", deterministic=deterministic) as session:
            assert session.run(guest_ms=250)["outcome"] == "guest_time"
            state = session.save_state()["artifact"]
            before = session.screenshot()
            scene = project.debug_save_scene("pad", _pad_scene(before))["id"]
            checked = session.scene_assert(scene, object="dot")
            assert checked["frame"]["frame_id"] == before["metadata"]["frame_id"]
            result = session.scene_click(scene, "dot", slice_ms=75)
            assert result["status"] == "matched", result
            assert result["input"]["frame_id"] == checked["frame"]["frame_id"]
            assert result["input"]["delivered"] is not deterministic
            assert result["input"]["held"] is deterministic
            red = session.frame_probe([[74, 40]])["samples"][0]["rgb"]
            rgba = session.frame_rgba()
            assert list(rgba.pixel(74, 40)) == red + [255]
            assert rgba.sha256 == hashlib.sha256(rgba.pixels).hexdigest()
            with pytest.raises(SceneError) as mismatch:
                session.scene_assert(scene, object="dot")
            assert mismatch.value.result["snapshot_matches_probe"]
            assert mismatch.value.result["overlay"]
            session.load_state(state)
            with pytest.raises(ValueError, match="frame_id"):
                session.click(74, 40, frame_id=before["metadata"]["frame_id"])
            click = session.click_frame(74, 40)
            grid = click["frame"]["metadata"]["coordinate_grid"]
            assert grid["target"] == [74, 40] and grid["source_sha256"] == before["sha256"]
            assert click["click"]["frame_id"] == click["frame_id"]
            session.run(guest_ms=250)
            assert session.frame_rgba().pixels == rgba.pixels
    with Project(database) as project:
        historical = project.debug_scene_observation(result["observation"])
        assert historical["historical"] and historical["result"]["input"] == result["input"]
        assert project.debug_scene_overlay(scene)["kind"] == "scene-overlay"
