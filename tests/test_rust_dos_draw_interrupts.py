"""Guard frame history across native stops and queued input."""
import os
from types import SimpleNamespace
import time

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_probe import RustDOSProbeError
from fdisbull.rust_dos_timeline import RustDOSTimelineMixin
from test_rust_dos_timeline import TAP, painter as painter


@pytest.mark.parametrize("end_count", [0, 1, 2])
def test_input_drain_requires_same_draw_as_first_observed(end_count):
    # The counter is relative to the *initial* state. Holding at one is
    # valid while draining. Regressing to zero or advancing twice is not.
    d = object.__new__(RustDOSTimelineMixin)
    d.probe = SimpleNamespace(_request_deadline=time.monotonic()+5)

    def sample(n, count, queue):
        return dict(input_queue=queue, activity=dict(frames_drawn=count),
                    state_seq=n, stop_seq=n, paused=True)

    stops = iter([sample(1, 1, 1), sample(2, end_count, 0)])
    d._raw_status = lambda: sample(0, 0, 0)
    d._guest_ns = lambda st: st["state_seq"] * 1000000
    d._run_deterministic = lambda **kw: dict(op=7, outcome="guest_time", status=next(stops))

    def capture(step, *, reason):
        n = step["status"]["state_seq"]
        return dict(frame_id=n, frame_sha256=str(n)*64, inputs=[]), None

    d._draw_sample = capture
    if end_count != 1:
        with pytest.raises(RustDOSProbeError, match="skipped or regressed"):
            d._timeline_step()
        return
    result = d._timeline_step()
    assert result["samples"] == 2 and result["input_drain_ns"] == 1000000
    assert result["first_observed"]["frame_id"] == 1 and result["frame_id"] == 2


def test_start_during_undrained_tap_preserves_live_timeline(painter):
    d = painter
    initial = d.timeline_start()
    op = d.frame_inputs(TAP)["op"]
    assert d.status()["input_queue"] == 2 and d.status()["quiescent"] is False
    with pytest.raises(ValueError, match="Drain queued frame input"):
        d.timeline_start()
    assert d.timeline_status()["valid"], d.timeline_status()["invalid_reason"]
    assert d.timeline_status()["point"] == initial["point"]
    assert d.timeline_status()["current_dirty"] and d.status()["input_queue"] == 2
    assert d.timeline_rewind(0)["restored"]["unconfirmed_input_ops"] == [op]


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires stock Rust-DOS")
@pytest.mark.parametrize("sampling", ["step", "guest-ms"])
@pytest.mark.parametrize("watch", [True, False])
def test_timeline_interrupt_stops_preserve_semantics(tmp_path, sampling, watch):
    game = tmp_path / "game"
    game.mkdir()
    target = game / "WRITE.COM"
    target.write_bytes(bytes.fromhex("c6 06 0a 01 2a b8 07 4c cd 21 00"))
    with Project.create(tmp_path / "interrupt.fdb", target, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos", deterministic=True) as d:
            if watch:
                d.watchpoint("1000:010A")
            d.timeline_start()
            with pytest.raises(RustDOSProbeError) as stopped:
                d.timeline_advance(sampling=sampling)
            details = getattr(stopped.value, "result", {})
            assert not d.closed and not details["completed"]
            stop = details["status"]["stop"]
            assert stop["reason"] == ("watchpoint" if watch else "program_exit")
            assert d.status()["stop"]["op"] == stop["op"]
            assert not d.timeline_status()["valid"]
            if watch:
                assert stop["icount"] == 1 and stop["watch"]["new"] == "2A"
            else:
                assert stop["exit"]["code"] == 7


def test_empty_queue_with_pending_receipt_is_a_follow_up_on_new_history(painter):
    d = painter
    d.timeline_start()
    op = d.frame_inputs(TAP)["op"]
    d.timeline_advance()
    new = d.timeline_start()
    assert new["pending_input_receipts"] == [op]
    assert not new["current_dirty"] and new["input_events_used"] == 0
    result = d.timeline_advance(2)
    assert result["timeline"]["input_events_used"] == 0
    receipts = [r for row in result["frames"] for r in row["native_frame"]["inputs"]]
    assert all(r["op"] == op and r["follow_up"] for r in receipts)
    assert receipts[-1]["delivered"]


def test_spatial_guard_refuses_replacement_before_invalidation(painter, monkeypatch):
    d = painter
    previous = d.timeline_start()
    monkeypatch.setattr(d, "_spatial_guard_active", True, raising=False)
    with pytest.raises(ValueError, match="spatial guard"):
        d.timeline_start()
    assert d.timeline_status()["valid"] and d.timeline_status()["point"] == previous["point"]
