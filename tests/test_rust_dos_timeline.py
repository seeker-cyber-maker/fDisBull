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
    status = s.timeline_status()
    assert status["sample_ms"] == 1 and status["max_samples_per_draw"] == 640
    steps = s.advance_frames(2)
    assert steps["completed_frames"] == 2
    for step in steps["frames"]:
        assert step["frames_drawn"] == step["frames_drawn_before"] + 1
        assert step["completed"] and not step["exact_renderer_boundary"]
        observation = step["draw_observation"]
        assert observation["sample"] == step["samples"]
        assert observation["first_changed_ns"] == step["guest_stop_ns"]
        assert step["input_drain_ns"] == 0
        first = step["first_observed"]
        assert first["guest_ns"] == observation["first_changed_ns"]
        assert first["pixel_format"] == "RGB24" and first["exact_renderer_boundary"] is False
        for key in ("frame_id", "frame_sha256", "frames_drawn", "op", "state_revision", "stop_seq", "inputs"):
            assert first[key] == step[key]
        # The painter runs continuously. Each observed pair of paused
        # clocks must span adjacent whole-ms ticks, allowing CPU overrun.
        last = observation["last_unchanged_ns"] // 1_000_000
        assert observation["first_changed_ns"] // 1_000_000 == last + 1
        assert last + 1 == step["guest_start_ns"] // 1_000_000 + step["samples"]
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
    assert back["restored"]["display_verified"]
    assert len(back["restored"]["unconfirmed_input_ops"]) == 1
    assert back["timeline"]["pending_input_receipts"] == []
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


@pytest.mark.parametrize("increment, expected_calls", [(0, 640), (2, 1), (-1, 1)])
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


@pytest.mark.parametrize("final_count", [17, 18, 19])
def test_observation_precedes_queued_input_drain(final_count):
    from types import SimpleNamespace
    from time import monotonic
    from unittest.mock import Mock

    from fdisbull.rust_dos_timeline import RustDOSTimelineMixin

    session = RustDOSTimelineMixin()
    session.probe = SimpleNamespace(_request_deadline=monotonic() + 5)
    session._guest_ns = lambda status: status["activity"]["emulated_ns"]
    session._frame_input_ops = [41]
    session.input_result = Mock(side_effect=[
        dict(state="pending", delivered=False, native={}),
        dict(state="done", delivered=True, native={"end": {"emu_ns": 3_000_000}}),
    ])
    statuses = [dict(paused=True, input_queue=int(i < 3), state_seq=i, stop_seq=i, icount=10 * i,
                     cs_ip=f"05AA:{256 + i:04X}", stop=dict(reason="time", op=i),
                     cpu_mode="v86", program="PAINT.COM", video=dict(mode=19, frame=dict(width=320, height=200)),
                     activity=dict(frames_drawn=count, emulated_ns=1_000_000 * i + i))
                for i, count in enumerate([17, 18, final_count], start=1)]
    session._raw_status = Mock(side_effect=[
        {"activity": {"frames_drawn": 17, "emulated_ns": 100}}, *statuses[1:]])
    session._run_deterministic = Mock(side_effect=[
        dict(outcome="guest_time", op=i, status=status) for i, status in enumerate(statuses, start=1)])
    session._frame = Mock(side_effect=[
        (dict(state_revision=i, frames_drawn=18, frame_id=i, frame_sha256=f"rgb{i}",
              width=320, height=200, video_mode=19), b"") for i in (2, 3)])
    if final_count != 18:
        with pytest.raises(RustDOSProbeError, match="skipped or regressed"):
            session._timeline_step()
        session._frame.assert_called_once()
        assert session._frame_input_ops == [41]
        return
    step = session._timeline_step()
    assert session._frame.call_count == 2
    first = step["first_observed"]
    assert first["frame_sha256"] == "rgb2" and step["frame_sha256"] == "rgb3"
    assert first["guest_ns"] == 2_000_002 and first["frames_drawn"] == 18
    assert (first["cs_ip"], first["icount"], first["input_queue"]) == ("05AA:0102", 20, 1)
    assert first["op"] == first["state_revision"] == first["stop_seq"] == 2
    assert first["inputs"] == [dict(op=41, state="pending", delivered=False, delivered_ns=None, follow_up=False)]
    assert step["inputs"] == [dict(op=41, state="done", delivered=True, delivered_ns=3_000_000, follow_up=False)]
    assert session._frame_pending_ops == session._frame_input_ops == []
    assert step["draw_observation"] == dict(last_unchanged_ns=1_000_001,
                                            first_changed_ns=2_000_002, sample=2)
    assert step["samples"] == 3 and step["input_drain_ns"] == 1_000_001
    assert all(call.kwargs["guest_ms"] == 1 for call in session._run_deterministic.call_args_list)


def test_native_rewind_rejects_display_divergence(painter, monkeypatch):
    s = painter
    s.timeline_start()
    s.timeline_advance()
    frame = s._frame

    def divergent_frame():
        meta, rgb = frame()
        return dict(meta, frame_sha256="0" * 64), rgb

    monkeypatch.setattr(s, "_frame", divergent_frame)
    with pytest.raises(RustDOSProbeError, match="display readback mismatch"):
        s.timeline_rewind()
    assert s.closed


def test_native_tap_receipt_survives_queue_drain(painter):
    s = painter
    s.timeline_start()
    with pytest.raises(ValueError, match="at most one key"):
        s.timeline_advance(inputs=[{"frame": 0, "edges": TAP + [dict(e, key="b") for e in TAP]}])
    result = s.timeline_advance(4, inputs=[{"frame": 0, "edges": TAP}])
    frames = [item["native_frame"] for item in result["frames"]]
    # PAINT starts at 100 ms. The down and up are delivered at the
    # 110/120 ms ticks, and the operation ends at the 130 ms tick.
    first, second, third, fourth = [f["inputs"] for f in frames]
    op = first[0]["op"]
    observed = frames[0]["first_observed"]
    assert observed["input_queue"] > 0 and observed["inputs"] == first
    assert observed["guest_ns"] == frames[0]["draw_observation"]["first_changed_ns"]
    assert observed["guest_ns"] < frames[0]["guest_stop_ns"]
    assert observed["frames_drawn"] == frames[0]["frames_drawn"]
    assert observed["frame_sha256"] != frames[0]["frame_sha256"]
    assert first == [dict(op=op, state="pending", delivered=False, delivered_ns=None, follow_up=False)]
    assert second == [dict(first[0], follow_up=True)]
    native = s.input_result(op)["native"]
    when = native["end"]["emu_ns"]
    assert frames[1]["guest_stop_ns"] < when <= frames[2]["guest_stop_ns"]
    assert third == [dict(op=op, state="done", delivered=True, delivered_ns=when, follow_up=True)]
    assert fourth == []
    assert result["timeline"]["pending_input_receipts"] == []
    assert result["timeline"]["input_events_used"] == 2


@pytest.mark.parametrize("bad", [{"error": "cancelled"}, {"superseded_by": 12}, {"end": {}}])
def test_pending_input_refuses_inconsistent_native_evidence(bad):
    from fdisbull.rust_dos_timeline import RustDOSTimelineMixin

    s = RustDOSTimelineMixin()
    s._frame_pending_ops = [10]
    s.input_result = lambda op: dict(delivered=False, state="pending", native=bad)
    with pytest.raises(RustDOSProbeError, match="Frame input failed"):
        s._draw_input_receipts({})


def test_first_sample_is_captured_once_without_input_drain(painter, monkeypatch):
    from unittest.mock import Mock

    capture = Mock(wraps=painter._frame)
    monkeypatch.setattr(painter, "_frame", capture)
    step = painter.advance_frames()["frames"][0]
    capture.assert_called_once()
    first = step["first_observed"]
    status = painter.probe.status()
    assert first["guest_ns"] == status["activity"]["emulated_ns"]
    assert first["icount"] == status["icount"] and first["cs_ip"] == status["cs_ip"]
    assert first["input_queue"] == 0 and first["inputs"] == []
    assert first["video_mode"] == status["video"]["mode"]
    assert (first["width"], first["height"]) == (status["video"]["frame"]["width"],
                                                 status["video"]["frame"]["height"])


@pytest.mark.parametrize("field,changed", [
    ("state_seq", 2), ("stop_seq", 2), ("icount", 501), ("cs_ip", "05AA:0102"),
    ("stop", dict(op=2, reason="time")), ("video", dict(mode=19, frame=dict(width=640, height=400))),
    ("activity", {"frames_drawn": 43, "emulated_ns": 2000000}), ("paused", False), ("input_queue", 1),
])
def test_draw_capture_rejects_stop_change(field, changed):
    from unittest.mock import Mock
    from fdisbull.rust_dos_timeline import RustDOSTimelineMixin

    session = RustDOSTimelineMixin()
    status = dict(paused=True, input_queue=0, state_seq=1, stop_seq=1, icount=500, cs_ip="05AA:0100",
                  cpu_mode="v86", program="PAINT.COM", video=dict(mode=19, frame=dict(width=320, height=200)),
                  stop=dict(op=1, reason="time"), activity=dict(frames_drawn=42, emulated_ns=2000000))
    session._frame = Mock(return_value=(dict(state_revision=1, frames_drawn=42, video_mode=19,
                                             width=320, height=200), b""))
    session._raw_status = lambda: {**status, field: changed}
    session._guest_ns = lambda s: s["activity"]["emulated_ns"]
    with pytest.raises(RustDOSProbeError, match="Draw changed"):
        session._draw_sample(dict(op=1, status=status))
