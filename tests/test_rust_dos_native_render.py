"""A completed debugger composition is separate from the CPU stop and host presentation."""

from copy import deepcopy
from hashlib import sha256
import os
import sys
from unittest.mock import Mock

import pytest

from fdisbull.rust_dos_probe import RustDOSProbe, RustDOSProbeError
from test_rust_dos_draw_identity import _frame, _paused, session as session
from test_rust_dos_draw_images import _check_png
from test_rust_dos_frame_tap import _latch, tick as tick
from test_rust_dos_native_retrace import _still


def test_render_requires_a_negotiated_retrace_and_guarded_raw_read(tmp_path):
    probe = RustDOSProbe(sys.executable, tmp_path, deterministic=True)
    version = dict(name="rust-dos", api_version=1, instance="0123456789abcdef",
                   features=["ops", "if_state_seq", "next_render_v1"])
    probe._json_request = Mock(return_value=version)
    with pytest.raises(RustDOSProbeError):
        probe.negotiate_native(timeout=1)
    version["features"].append("next_retrace_v1")
    assert "next_render_v1" in probe.negotiate_native(timeout=1)
    probe._request = Mock(return_value=b"abc")
    for op, seq in [(None, 2), (True, 2), (10, None), (10, False)]:
        with pytest.raises(RustDOSProbeError):
            probe.completed_render_rgb(op=op, state_seq=seq, size=(1, 1))
    probe._request.assert_not_called()
    assert probe.completed_render_rgb(op=10, state_seq=2, size=(1, 1)) == b"abc"
    call = probe._request.call_args
    assert call.args == ("GET", "/api/completed_render?op=10")
    assert call.kwargs["if_state_seq"] == 2 and call.kwargs["rgb_size"] == (1, 1)


def test_retrace_offer_alone_never_falls_back_to_a_screenshot(tick):
    d, _ = tick
    with pytest.raises(ValueError, match="next_render_v1"):
        d.advance_frames(sampling="render")
    d.probe.native_control.assert_not_called()
    d._frame.assert_not_called()


@pytest.fixture
def render(tick):
    d, end = tick
    d._native_feature = lambda name: name in {"next_render_v1", "next_retrace_v1"}
    d.probe.native_control.return_value.update(composition_requested=True)
    end["completed_render"] = dict(stage="requested_debug_composition", op=42, state_seq=42,
                                   stop_seq=42, emu_ns=98000000, icount=9800, cs_ip="1000:0100",
                                   latch_seq=7, width=1, height=1, pixel_format="RGB24",
                                   sha256=sha256(b"abc").hexdigest(), host_present_observed=False,
                                   vga_dirty=False)
    return d, end


def test_render_reads_frozen_rgb_and_leaves_no_sampling_override(render):
    d, end = render
    frame, = d.advance_frames(sampling="render")["frames"]
    assert frame["sampling"] == "render" and not frame["exact_renderer_boundary"]
    assert frame["completed_render"] == frame["first_observed"]["completed_render"] == end["completed_render"]
    assert frame["completed_render"]["sha256"] == frame["frame_sha256"]
    assert not d._render_sampling and not d._retrace_sampling
    d.probe.native_control.assert_called_once_with("next_render", {"until_ms": 730}, if_state_seq=41, timeout=2.0)
    d._frame.assert_called_once_with(render_op=42)


@pytest.mark.parametrize("fault", [
    "ack", "missing", "op", "state_seq", "latch_seq", "cs_ip", "emu_ns", "host_present_observed",
    "sha256", "width", "changed", "pixels", "read_lost",
])
def test_invalid_render_cannot_replay_or_recompose(render, fault):
    d, end = render
    if fault == "ack":
        d.probe.native_control.return_value.pop("composition_requested")
    elif fault == "missing":
        end.pop("completed_render")
    elif fault == "pixels":
        d._frame.return_value = _frame(42)[0], b"xyz"
    elif fault == "read_lost":
        d._frame.side_effect = TimeoutError("lost cached image")
    elif fault == "changed":
        start = dict(_paused(41, 90, 9), display_latch=_latch(6))
        replaced = deepcopy(end)
        replaced["completed_render"]["vga_dirty"] = True
        d._raw_status.side_effect = [start, start, replaced]
    else:
        end["completed_render"][fault] = {"host_present_observed": 0, "sha256": "0"*64}.get(fault, -1)
    with pytest.raises((RustDOSProbeError, TimeoutError)):
        d.advance_frames(sampling="render")
    assert d.closed and d._frame.call_count <= 1
    d.probe.native_control.assert_called_once()
    d._run_deterministic.assert_not_called()


def test_interruption_never_requests_cached_pixels(render):
    d, end = render
    end["stop"]["reason"] = "breakpoint"
    end.pop("completed_render")
    with pytest.raises(RustDOSProbeError, match="breakpoint"):
        d.advance_frames(sampling="render")
    assert not d.closed
    d._frame.assert_not_called()


def test_render_and_input_drained_checkpoint_keep_distinct_images(render):
    d, end = render
    start = dict(_paused(41, 90, 9), display_latch=_latch(6))
    d._raw_status.side_effect = None
    d._raw_status.return_value = start
    d._frame.return_value = _frame(41)
    d.timeline_start()
    queued = dict(start, input_queue=1, quiescent=False)
    end.update(input_queue=1, quiescent=False)
    last = dict(_paused(43, 100, 9), display_latch=_latch(7))
    d._raw_status.side_effect = [queued, queued, end, last, last]
    late = _frame(43, frame_sha256=sha256(b"xyz").hexdigest())[0], b"xyz"
    d._frame.side_effect = [_frame(42), late, late]
    d._run_deterministic = Mock(return_value=dict(op=43, status=last, outcome="guest_time"))
    result = d.timeline_advance(sampling="render")
    frame = result["frames"][0]["native_frame"]
    assert result["timeline"]["point_kind"] == "requested-composition"
    assert frame["completed_render"]["op"] == 42 and frame["op"] == 43
    assert frame["completed_render"]["sha256"] != frame["frame_sha256"]
    d._artifact = lambda name, kind, data, metadata: metadata
    first = d.timeline_image(observation="first_observed")
    assert first["historical_reference"] and first["completed_render"] == end["completed_render"]
    assert "completed_render" not in d.timeline_image()
    assert d._checkpoint_render is None


@pytest.mark.skipif(not os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN"), reason="requires native fork")
def test_live_repeated_compositions_are_separate_and_stale_after_rewind(tmp_path):
    with _still(tmp_path) as d:
        assert d.status()["capabilities"]["native_next_render"]
        d.timeline_start(max_frames=3)
        rows = []
        for _ in range(2):
            record, = d.timeline_advance(sampling="render", timeout_ms=30000)["frames"]
            frame = record["native_frame"]
            receipt = frame["completed_render"]
            assert receipt["op"] == frame["op"] and receipt == d.status()["completed_render"]
            assert receipt["stage"] == "requested_debug_composition" and not receipt["host_present_observed"]
            assert receipt["sha256"] == frame["frame_sha256"] and not frame["draw_count_advanced"]
            first = d.timeline_image(observation="first_observed")
            assert first["metadata"]["completed_render"] == receipt
            assert d.timeline_image()["sha256"] == first["sha256"]
            _check_png(d, first, tmp_path / f"render-{len(rows)}.png", receipt["sha256"])
            rows.append(receipt)
        assert rows[0]["op"] != rows[1]["op"] and rows[0]["sha256"] == rows[1]["sha256"]
        assert d.timeline_rewind(1)["restored"]["display_verified"]
        status = d.status()
        assert "completed_render" not in status
        with pytest.raises(RustDOSProbeError):
            d.probe.completed_render_rgb(op=rows[0]["op"], state_seq=status["state_seq"],
                                         size=(receipt["width"], receipt["height"]))
        assert d.timeline_image(observation="first_observed")["metadata"]["completed_render"] == rows[0]
