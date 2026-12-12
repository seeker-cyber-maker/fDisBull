"""Observed VGA draws with native deterministic Rust-DOS stops."""
import os

import pytest

from fdisbull.debug_timeline import validate_edges
from fdisbull.project import Project
from fdisbull.rust_dos_probe import RustDOSProbeError


# Paint alternating full-screen colors, latching any BIOS key at DS:0102.
PAINT = bytes.fromhex(
    "eb 01 00 b8 13 00 cd 10 b8 00 a0 8e c0 fc b8 04 04 "
    "31 ff b9 00 7d f3 ab 35 05 05 "  # fill VGA memory and toggle color
    "50 b4 01 cd 16 74 07 30 e4 cd 16 a2 02 01 58 eb e5"
)
TAP = [{"key": "a", "pressed": True}, {"key": "a", "pressed": False}]


@pytest.fixture
def painter(tmp_path):
    if not os.environ.get("RUST_DOS_BIN"):
        pytest.skip("requires RUST_DOS_BIN")
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "PAINT.COM"
    binary.write_bytes(PAINT)
    with Project.create(tmp_path / "paint.fdb", binary, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True) as session:
            assert session.run(guest_ms=100)["outcome"] == "guest_time"
            yield session


def test_paired_edges_are_opt_in():
    with pytest.raises(ValueError, match="Duplicate"):
        validate_edges(TAP)
    validate_edges(TAP, allow_taps=True)
    for invalid in (TAP[::-1], TAP + TAP, TAP[:1] * 2):
        with pytest.raises(ValueError, match="Duplicate"):
            validate_edges(invalid, allow_taps=True)


def test_native_frame_key_ownership(painter):
    s = painter
    steps = s.advance_frames(2)
    assert steps["completed_frames"] == 2
    for step in steps["frames"]:
        assert step["frames_drawn"] == step["frames_drawn_before"] + 1
        assert step["completed"] and not step["exact_renderer_boundary"]
    down = s.frame_inputs([{"key": "shift", "pressed": True}])
    assert down["held"] and down["frame_keys"] == ["shift"]
    s.advance_frames()
    assert s.memory("lin:417", length=1)["hex"] == "02"
    with pytest.raises(ValueError, match="Release held"):
        s.timeline_start()
    with pytest.raises(ValueError, match="live lease"):
        s.keyboard_press("a", modifiers=["shift"])
    up = s.frame_inputs([{"key": "shift", "pressed": False}])
    assert not up["frame_keys"]
    s.advance_frames()
    assert s.memory("lin:417", length=1)["hex"] == "00"


@pytest.mark.parametrize("storage", ["full", "delta"])
def test_native_timeline_replay(painter, storage):
    s = painter

    def draw():
        result = s.timeline_advance(2, inputs=[{"frame": 0, "edges": TAP}])
        assert result["timeline"]["point_kind"] == "observed-draw"
        assert result["completed_frames"] == 2
        assert s.memory("1000:0102", length=1)["hex"] == "61"
        frames = [f["native_frame"] for f in result["frames"]]
        assert frames[0]["frames_drawn"] == frames[1]["frames_drawn_before"]
        assert frames[-1]["frame_sha256"] == s.frame_probe([])["frame_sha256"]
        return [(f["guest_stop_ns"], f["frame_sha256"]) for f in frames]

    start = s.timeline_start(max_frames=2, storage_mode=storage)
    with pytest.raises(ValueError, match="paired"):
        s.timeline_advance(2, inputs=[{"frame": 1, "edges": TAP[:1]}])
    assert s.timeline_status()["point"] == start["point"]
    first = draw()
    assert s.project.debug_artifacts(run=s.run_id)["artifacts"] == []
    image = s.timeline_image()
    assert image["metadata"]["frame_sha256"] == first[-1][1]
    pin = s.timeline_pin()
    assert pin["sha256"] == s.timeline_status()["checkpoint_sha256"]

    back = s.timeline_rewind(2)
    assert back["timeline"]["point"] == start["point"]
    assert s.memory("1000:0102", length=1)["hex"] == "00"
    assert draw() == first
    assert s.timeline_status()["branch"] != start["branch"]
    advanced = s.timeline_advance()["timeline"]
    assert advanced["available_back"] == 2 and advanced["retained_points"] == 3
    with pytest.raises(ValueError, match="exceeds"):
        s.timeline_rewind(3)
    s.timeline_rewind(2)
    assert s.frame_probe([])["frame_sha256"] == first[0][1]
    s.load_state(pin["artifact"])
    assert not s.timeline_status()["valid"]
    assert s.frame_probe([])["frame_sha256"] == first[-1][1]
    assert s.timeline_stop()["released_bytes"] > 0


def test_native_timeline_script_and_dirty_point(painter):
    s = painter
    result = s.script({"format": "fdisbull-script-1", "backend": "rust-dos", "steps": [
        {"op": "timeline-start", "max_captures": 3},
        {"op": "frame-inputs", "edges": TAP},
        {"op": "timeline-rewind", "frames": 0},
        {"op": "timeline-advance", "frames": 2, "inputs": [{"frame": 0, "edges": TAP}]},
        {"op": "memory", "address": "1000:0102", "length": 1, "as": "key"},
        {"op": "assert", "value": "$key.hex", "equals": "61"},
    ]})
    assert result["ok"], result["error"]
    with pytest.raises(ValueError, match="capture budget"):
        s.timeline_advance()
    assert s.timeline_status()["valid"]
    s.run(guest_ms=20)
    assert not s.timeline_status()["valid"]


def test_native_timeline_stops_on_breakpoint(painter):
    s = painter
    # Stop before the next VGA fill. Pausing here is not a completed draw.
    code = s.registers()["cs"]
    bp = s.breakpoint({"space": "segmented", "segment": code, "offset": "0111"})
    s.timeline_start()
    with pytest.raises(RustDOSProbeError, match="interrupted by breakpoint") as stopped:
        s.timeline_advance()
    assert stopped.value.result["completed"] is False
    assert not s.closed and not s.timeline_status()["valid"]
    assert s.status()["stop"]["breakpoint"] == bp["breakpoint_id"]


@pytest.mark.parametrize("increment, expected_calls", [(0, 128), (2, 1), (-1, 1)])
def test_draw_counter_requires_one_observed_increment(increment, expected_calls):
    from types import SimpleNamespace
    from time import monotonic
    from unittest.mock import Mock

    from fdisbull.rust_dos_timeline import RustDOSTimelineMixin

    session = RustDOSTimelineMixin()
    session.probe = SimpleNamespace(_request_deadline=monotonic() + 5)
    session._raw_status = lambda: {"activity": {"frames_drawn": 17}}
    session._run_deterministic = Mock(return_value={
        "outcome": "guest_time",
        "status": {"paused": True, "input_queue": 0, "activity": {"frames_drawn": 17 + increment}},
    })
    with pytest.raises(RustDOSProbeError) as stopped:
        session._timeline_step()
    assert not stopped.value.result["completed"]
    assert session._run_deterministic.call_count == expected_calls
