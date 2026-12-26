"""Typed display observations keep controller, CPU and guest input distinct."""
from copy import deepcopy
from unittest.mock import Mock
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_probe import RustDOSProbeError
from fdisbull.rust_dos_retrace import tap_receipt
from test_rust_dos_draw_identity import _frame, _paused, session as session
from test_rust_dos_timeline import PAINT, TAP

FORK = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN")


def _latch(n):
    return dict(seq=n, retraces_crossed=1, edge_ns=n*14000000-250000, observed_ns=n*14000000, frames_drawn=9)


def _edge(down, ms, control):
    return dict(pressed=down, source="frame_start" if down else "tick", tick=ms//10, emu_ns=ms*1000000,
                icount=ms*100, cs_ip="1000:0100", cpu_mode="real", frames_drawn=9, control_op=control,
                kbc_before=0, kbc_after=1)


@pytest.fixture
def tick(session):
    d = session
    d._native_feature = lambda feature: feature in ("next_retrace_v1", "frame_tap_v1")
    d._timeline_admit = Mock()
    d.probe.native_control = Mock(return_value=dict(ok=True, paused=False, op=42, retrace_from=6))
    start = dict(_paused(41, 90, 9), display_latch=_latch(6))
    stop = dict(op=42, seq=42, icount=9800, reason="retrace", emu_ns=98000000,
                retrace={"from": _latch(6), "to": _latch(7), "single": True})
    end = dict(_paused(42, 98, 9), stop=stop, display_latch=_latch(7))
    end["deterministic"].update(until_ms=None, draw_from=None, retrace_from=None)
    d._raw_status.side_effect = [start, start, end]
    d._wait_deterministic = Mock(return_value=end)
    d._frame.return_value = _frame(42)
    d._run_deterministic = Mock(side_effect=AssertionError("unexpected second resume"))
    return d, end


def test_static_latch_is_an_independent_unit(tick):
    d, end = tick
    frame, = d.advance_frames(sampling="retrace")["frames"]
    assert frame["retrace"] == end["stop"]["retrace"]
    assert not frame["draw_count_advanced"] and frame["frames_drawn_before"] == frame["frames_drawn"]
    assert frame["first_observed"]["guest_ns"] == 98000000 and frame["op"] == 42
    assert not frame["exact_renderer_boundary"]
    d.probe.native_control.assert_called_once_with("next_retrace", {"until_ms": 730}, if_state_seq=41, timeout=2.0)


@pytest.mark.parametrize("fault", ["ack", "origin", "clock", "stamp", "single", "retained_deadline",
                                   "retained_draw", "stale"])
def test_unconfirmed_latch_cannot_be_replayed(tick, fault):
    d, end = tick
    if fault == "ack":
        d.probe.native_control.return_value["retrace_from"] = 5
    elif fault == "origin":
        end["stop"]["retrace"]["from"]["seq"] -= 1
    elif fault == "clock":
        end["display_latch"]["observed_ns"] = 110000000
    elif fault == "stamp":
        end["stop"]["retrace"]["to"]["frames_drawn"] -= 1
    elif fault == "single":
        end["stop"]["retrace"]["single"] = 1
    elif fault == "retained_draw":
        end["deterministic"]["draw_from"] = 0
    elif fault == "retained_deadline":
        end["deterministic"]["retrace_from"] = 6
    else:
        end["stop"]["seq"] = 41
    with pytest.raises(RustDOSProbeError):
        d.advance_frames(sampling="retrace")
    assert d.closed and d.probe.native_control.call_count == 1
    d._run_deterministic.assert_not_called()


def test_coalesced_refresh_stays_inspectable(tick):
    d, end = tick
    end["display_latch"]["retraces_crossed"] = 2
    end["stop"]["retrace"].update(to=deepcopy(end["display_latch"]), single=False)
    with pytest.raises(RustDOSProbeError, match="coalesced"):
        d.advance_frames(sampling="retrace")
    assert not d.closed
    d._frame.assert_not_called()


def _tap():
    owner = dict(emu_ns=90000000, icount=9000, cs_ip="1000:0100", frames_drawn=9, resume=42,
                 cpu_mode="real", controls={42: (90000000, 98000000, 9000, 9800),
                                            43: (98000000, 100000000, 9800, 10000)})
    end = dict(emu_ns=100000000, type="input_delivered", cause=8, op=43, icount=10000,
               frame_input_op=8, frame_start_requested=True, frame_input_verified=True,
               frame_edges=[_edge(True, 90, 42), _edge(False, 100, 43)])
    return owner, end


def _interrupted_tap(tick):
    d, _ = tick
    owner, end = _tap()
    owner["controls"].clear()
    end["frame_edges"][1]["control_op"] = 42
    end["op"] = 42
    d._frame_input_ops = [8]
    d._tap_owners = {8: owner}
    start = dict(_paused(41, 90, 9, 2), display_latch=_latch(6))
    first = dict(_paused(42, 100, 9), display_latch=_latch(6))
    first["deterministic"].update(until_ms=None, draw_from=None, retrace_from=None)
    first["stop"] = dict(op=42, seq=42, icount=10000, reason="breakpoint", emu_ns=100000000,
                         retrace={"from": _latch(6), "to": _latch(6), "single": False})
    d._raw_status.side_effect = [start, start, first]
    d._wait_deterministic.return_value = first
    d.input_result = Mock(return_value=dict(delivered=True, state="done", native=dict(end=end)))
    return d, first, end


def test_breakpoint_retires_delivered_tap_before_next_advance(tick):
    d, first, end = _interrupted_tap(tick)
    with pytest.raises(RustDOSProbeError, match="breakpoint") as exc:
        d.advance_frames(sampling="retrace")
    assert not d.closed
    assert not d._frame_input_ops and not d._tap_owners
    receipt, = exc.value.result["inputs"]
    assert receipt["frame_input_verified"] and receipt["frame_edges"] == end["frame_edges"]
    d._frame.assert_not_called()

    new = dict(_latch(7), observed_ns=112000000, edge_ns=111750000)
    stop = dict(op=43, seq=43, icount=11200, reason="retrace", emu_ns=112000000,
                retrace={"from": _latch(6), "to": new, "single": True})
    second = dict(_paused(43, 112, 9), display_latch=new, stop=stop)
    second["deterministic"].update(until_ms=None, draw_from=None, retrace_from=None)
    d._raw_status.side_effect = [first, first, second]
    d._wait_deterministic.return_value = second
    d.probe.native_control.return_value["op"] = 43
    d._frame.return_value = _frame(43)
    frame, = d.advance_frames(sampling="retrace")["frames"]
    assert frame["op"] == 43 and not frame["inputs"]
    assert [call.args[0] for call in d.probe.native_control.call_args_list] == ["next_retrace"] * 2
    d.input_result.assert_called_once_with(8)
    d._run_deterministic.assert_not_called()


@pytest.mark.parametrize("fault", ["pending", "cancelled", "partial", "unbound", "changed", "held"])
def test_interruption_cannot_release_an_unconfirmed_tap(tick, fault):
    d, first, end = _interrupted_tap(tick)
    if fault in ("pending", "cancelled"):
        d.input_result.return_value = dict(delivered=False, state=fault, native={})
    elif fault == "partial":
        end["frame_edges"].pop()
    elif fault == "unbound":
        end["frame_edges"][1]["control_op"] = 99
    elif fault == "changed":
        start = dict(_paused(41, 90, 9, 2), display_latch=_latch(6))
        d._raw_status.side_effect = [start, start, dict(first, state_seq=44)]
    else:
        first.update(input_queue=1, quiescent=False, frame_input=dict(
            end, frame_input_verified=False, frame_edges=end["frame_edges"][:1]))
    with pytest.raises(RustDOSProbeError):
        d.advance_frames(sampling="retrace")
    assert d.closed
    d._frame.assert_not_called()
    d.probe.native_control.assert_called_once()
    d._run_deterministic.assert_not_called()


def test_breakpoint_during_drain_retires_tap_with_both_windows(tick):
    d, first = tick
    owner, end = _tap()
    owner["controls"].clear()
    d._frame_input_ops = [8]
    d._tap_owners = {8: owner}
    first.update(input_queue=1, quiescent=False, frame_input=dict(
        end, frame_input_verified=False, frame_edges=end["frame_edges"][:1]))
    start = dict(_paused(41, 90, 9, 2), display_latch=_latch(6))
    final = dict(_paused(43, 100, 9), display_latch=_latch(7))
    final["stop"]["reason"] = "breakpoint"
    d._raw_status.side_effect = [start, start, first, final]
    d.input_result = Mock(side_effect=[dict(delivered=False, state="pending", native={}),
                                       dict(delivered=True, state="done", native=dict(end=end))])
    d._run_deterministic = Mock(return_value=dict(op=43, status=final, outcome="breakpoint"))
    with pytest.raises(RustDOSProbeError, match="breakpoint") as exc:
        d.advance_frames(sampling="retrace")
    receipt, = exc.value.result["inputs"]
    assert receipt["frame_input_verified"] and receipt["frame_edges"] == end["frame_edges"]
    assert not d.closed and not d._frame_input_ops and not d._tap_owners
    d._run_deterministic.assert_called_once()
    d.probe.native_control.assert_called_once()


def test_tap_spans_two_different_operations_if_the_draw_precedes_release(tick):
    d, first = tick
    owner, end = _tap()
    d._frame_input_ops = [8]
    owner["controls"].clear()
    d._tap_owners = {8: owner}
    first.update(input_queue=1, quiescent=False, frame_input=dict(end, frame_input_verified=False,
                                                               frame_edges=end["frame_edges"][:1]))
    start = dict(_paused(41, 90, 9, 2), display_latch=_latch(6))
    final = dict(_paused(43, 100, 9), display_latch=_latch(7))
    d._raw_status.side_effect = [start, start, first, final]
    d._frame.side_effect = [_frame(42), _frame(43)]
    d.input_result = Mock(side_effect=[dict(delivered=False, state="pending", native={}),
                                       dict(delivered=True, state="done", native=dict(end=end))])
    d._run_deterministic = Mock(return_value=dict(op=43, status=final, outcome="guest_time"))
    frame, = d.advance_frames(sampling="retrace")["frames"]
    assert frame["input_drain_ns"] == 2000000
    pending, = frame["first_observed"]["inputs"]
    assert not pending["frame_input_verified"] and len(pending["frame_edges"]) == 1
    delivered, = frame["inputs"]
    assert delivered["frame_input_verified"] and delivered["frame_edges"] == end["frame_edges"]
    assert not d._tap_owners


@pytest.mark.parametrize("invalid", ["bool", "wrong_op", "late", "kbc", "tick", "control", "clock", "order"])
def test_refuse_unbound_controller_evidence(invalid):
    owner, end = _tap()
    down, up = end["frame_edges"]
    if invalid == "bool":
        down["icount"] = True
    elif invalid == "wrong_op":
        end["frame_input_op"] = 9
    elif invalid == "late":
        down["emu_ns"] += 1
    elif invalid == "kbc":
        up["kbc_after"] = up["kbc_before"]
    elif invalid == "tick":
        up.update(emu_ns=99000000, tick=9)
        end["emu_ns"] = 99000000
    elif invalid == "control":
        down["control_op"] = 31
    elif invalid == "clock":
        end["emu_ns"] = 99000000
    else:
        up["pressed"] = True
    with pytest.raises(RustDOSProbeError):
        tap_receipt(_paused(43, 100, 9), dict(end=end), 8, True, owner)


@pytest.mark.skipif(not FORK, reason="requires the native Rust-DOS fork")
@pytest.mark.parametrize("real", [False, True])
def test_live_tap_records_release_and_guest_observation(tmp_path, real):
    game = tmp_path / "game"
    game.mkdir()
    program = game / "PAINT.COM"
    program.write_bytes(PAINT)
    with Project.create(tmp_path / "paint.fdb", program, image="com") as p, p.debugger(
            FORK, game, backend="rust-dos", native_extensions=True, deterministic=True, real_mode=real) as d:
        assert d.run(guest_ms=100)["outcome"] == "guest_time"
        assert d.status()["capabilities"]["native_frame_tap"]
        d.timeline_start(max_frames=4)
        row = d.timeline_advance(inputs=[dict(frame=0, edges=TAP)], sampling="retrace")["frames"][0]["native_frame"]
        key, = row["inputs"]
        assert key["frame_input_verified"] and key["delivery_stage"] == "keyboard_controller"
        down, up = key["frame_edges"]
        assert down["source"] == "frame_start" and down["control_op"] == row["first_observed"]["op"]
        assert down["emu_ns"] == row["guest_start_ns"]
        assert down["tick"] < up["tick"] and up["emu_ns"] <= row["guest_stop_ns"]
        # Guest reading is a separate observation. No second tap is sent.
        for _ in range(2):
            if d.memory("1000:0102", length=1)["hex"] == "61":
                break
            d.timeline_advance(sampling="retrace")
        assert d.memory("1000:0102", length=1)["hex"] == "61"
        assert d.status()["input_queue"] == 0
        d.timeline_stop()


@pytest.mark.parametrize("fault", ["release_op", "release_time", "prefix", "queue", "down_mode", "draw_count"])
def test_reject_changed_pending_tap_or_unowned_tick(fault):
    owner, end = _tap()
    down, up = end["frame_edges"]
    final = _paused(43, 100, 9)
    first = dict(_paused(42, 98, 9, 1),
                 frame_input=dict(end, frame_input_verified=False, frame_edges=[deepcopy(down)]))
    tap_receipt(first, {}, 8, False, owner)
    if fault == "release_op":
        up["control_op"] = 99
    elif fault == "release_time":
        up["control_op"] = 42
    elif fault == "prefix":
        down["kbc_after"] = 2
    elif fault == "queue":
        final["input_queue"] = 1
    elif fault == "down_mode":
        down["cpu_mode"] = "v86"
    else:
        final["activity"]["frames_drawn"] = down["frames_drawn"] = up["frames_drawn"] = 10
    with pytest.raises(RustDOSProbeError):
        tap_receipt(final, dict(end=end), 8, True, owner)


def test_busy_controller_tick_edges_can_span_intermediate_drain_resumes():
    owner, end = _tap()
    owner["controls"].update({43: (98000000, 100000000, 9800, 10000),
                              44: (100000000, 105000000, 10000, 10500),
                              45: (105000000, 110000000, 10500, 11000)})
    end.update(emu_ns=110000000, op=45, icount=11000,
               frame_edges=[dict(_edge(True, 100, 43), source="tick"), _edge(False, 110, 45)])
    typed = tap_receipt(_paused(45, 110, 9), dict(end=end), 8, True, owner)
    assert typed["frame_input_verified"] and typed["frame_edges"] == end["frame_edges"]


@pytest.mark.parametrize("field,value", [
    ("cause", 9), ("cause", 8.0), ("op", 42), ("op", 43.0),
    ("type", "input_cancelled"), ("icount", 9999), ("icount", 10000.0), ("bytes", 2),
])
def test_frame_delivery_stamp_and_release_must_agree(field, value):
    owner, end = _tap()
    if field == "bytes":
        end["frame_edges"][1]["kbc_after"] = value
    else:
        end[field] = value
    with pytest.raises(RustDOSProbeError, match="Frame tap release"):
        tap_receipt(_paused(43, 100, 9), dict(end=end), 8, True, owner)
    assert "observed_edges" not in owner


def test_extended_tap_can_observe_two_bytes_for_each_edge():
    owner, end = _tap()
    for edge in end["frame_edges"]:
        edge["kbc_after"] = edge["kbc_before"] + 2
    assert tap_receipt(_paused(43, 100, 9), dict(end=end), 8, True, owner)["frame_input_verified"]


def test_latch_replacement_during_screenshot_closes_without_retry(tick):
    d, end = tick
    start = dict(_paused(41, 90, 9), display_latch=_latch(6))
    changed = deepcopy(end)
    changed["display_latch"]["edge_ns"] -= 1
    d._raw_status.side_effect = [start, start, changed]
    with pytest.raises(RustDOSProbeError, match="screenshot"):
        d.advance_frames(sampling="retrace")
    assert d.closed
    d.probe.native_control.assert_called_once()


def test_retrace_point_keeps_latch_identity_and_units(tick):
    d, end = tick
    start = dict(_paused(41, 90, 9), display_latch=_latch(6))
    d._raw_status.side_effect = None
    d._raw_status.return_value = start
    d._frame.return_value = _frame(41)
    d.timeline_start()
    d._raw_status.side_effect = [start, start, end, end]
    d._frame.return_value = _frame(42)
    d._artifact = lambda name, kind, data, metadata: metadata
    row = d.timeline_advance(sampling="retrace")["frames"][0]
    status = d.timeline_status()
    assert status["unit"] == row["native_frame"]["unit"]
    assert status["counter"] == "display_latch.seq" and status["point_kind"] == "observed-retrace"
    early = d.timeline_image(observation="first_observed")
    assert early["retrace"] == end["stop"]["retrace"]
    early["retrace"]["to"].clear()
    assert d.timeline_image(observation="first_observed")["retrace"] == end["stop"]["retrace"]
