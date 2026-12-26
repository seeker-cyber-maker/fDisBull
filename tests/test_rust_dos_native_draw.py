"""Negotiated next_draw, with the same checkpoint and input contract as stock."""

from copy import deepcopy
import os
from unittest.mock import Mock

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_draw_identity import _frame, _paused, session as session
from test_rust_dos_timeline import PAINT, TAP


LIVE = pytest.mark.skipif(not os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN"), reason="requires native fork")


@pytest.fixture
def native(session):
    d = session
    d._native_feature = lambda name: name == "next_draw"
    d._timeline_admit = Mock()
    d.probe.native_control = Mock(return_value=dict(ok=True, paused=False, op=42, draw_from=9))
    d._wait_deterministic = Mock(return_value=dict(
        _paused(42, 100, 10), stop={"op": 42, "reason": "draw", "draw": {"from": 9, "to": 10}}))
    end = d._wait_deterministic.return_value
    end["stop"].update(seq=42, icount=end["icount"], emu_ns=end["activity"]["emulated_ns"])
    end["deterministic"].update(until_ms=None, draw_from=None)
    d._run_deterministic = Mock(side_effect=AssertionError("unexpected timed resume"))
    return d


@pytest.mark.parametrize("fault", [
    "retained_retrace", "rearmed", "from", "to", "float", "missing", "clock", "seq", "typed_op",
    "retrace", "fast_resume",
])
def test_draw_receipt_must_stay_bound_through_screenshot(native, fault):
    d = native
    end = d._wait_deterministic.return_value
    current = deepcopy(end)
    if fault == "retained_retrace":
        end["deterministic"]["retrace_from"] = 0
    elif fault in ("retrace", "fast_resume"):
        end["stop"][fault] = {}
    elif fault == "rearmed":
        current["deterministic"]["retrace_from"] = 0
    elif fault == "missing":
        del current["stop"]["draw"]
    elif fault == "float":
        current["stop"]["draw"]["to"] = 10.0
    elif fault == "clock":
        current["stop"]["emu_ns"] -= 1
    elif fault == "seq":
        current["stop"]["seq"] -= 1
    elif fault == "typed_op":
        current["stop"]["op"] = 42.0
    else:
        current["stop"]["draw"][fault] += 1
    start = _paused(41, 90, 9)
    d._raw_status.side_effect = [start, start, current]
    d._frame.return_value = _frame(42, 10)
    with pytest.raises(RustDOSProbeError):
        d.advance_frames()
    assert d.closed and d._frame.call_count == int(fault not in ("retained_retrace", "retrace", "fast_resume"))
    d.probe.native_control.assert_called_once()
    d._run_deterministic.assert_not_called()


@pytest.mark.parametrize("reason", ["request", "pause"])
def test_operator_pause_is_not_a_draw_timeout(native, reason):
    d = native
    end = d._wait_deterministic.return_value
    end["stop"].update(reason=reason, draw={"from": 9, "to": 9})
    end["activity"]["frames_drawn"] = 9
    with pytest.raises(RustDOSProbeError, match="interrupted by " + reason) as error:
        d.advance_frames()
    assert not d.closed and error.value.result["status"] == end
    assert d._event.call_args.args[1]["outcome"] == reason
    d._frame.assert_not_called()
    d.probe.native_control.assert_called_once()
    d._run_deterministic.assert_not_called()


def test_native_draw_wait_timeout_keeps_the_reason_for_requesting_a_pause(native):
    end = native._wait_deterministic.return_value
    end["stop"].update(reason="request", draw={"from": 9, "to": 9})
    end["activity"]["frames_drawn"] = 9
    del native._wait_deterministic
    native.probe._json_request = Mock(return_value=dict(op=42, error="timed out waiting for the stop"))
    native._paused_status = Mock(return_value=end)
    with pytest.raises(RustDOSProbeError, match="interrupted by timeout") as error:
        native.advance_frames()
    assert not native.closed and error.value.result["status"]["stop"] == end["stop"]
    assert native._event.call_args.args[1]["outcome"] == "timeout"
    native._paused_status.assert_called_once_with()
    native.probe.native_control.assert_called_once()
    native._frame.assert_not_called()


def test_draw_then_timed_input_drain(native):
    d = native
    start = _paused(41, 90, 9, 2)
    draw = d._wait_deterministic.return_value
    draw.update(input_queue=1, quiescent=False)
    final = _paused(43, 101, 10)
    d._raw_status.side_effect = [start, start, draw, final]
    d._frame.side_effect = [_frame(42, 10), _frame(43, 10)]
    d._frame_input_ops = [8]
    d.input_result = Mock(side_effect=[
        dict(delivered=False, state="pending", native={}),
        dict(delivered=True, state="done", native={"end": {"emu_ns": 101000000}})])
    d._run_deterministic = Mock(return_value=dict(op=43, status=final, outcome="guest_time"))
    row = d.advance_frames()["frames"][0]
    assert row["sampling"] == "next_draw" and row["samples"] == 2
    assert row["draw_observation"]["native_draw"] == {"from": 9, "to": 10}
    assert row["first_observed"]["op"] == 42 and row["op"] == 43
    assert not row["first_observed"]["inputs"][0]["delivered"] and row["inputs"][0]["delivered"]
    assert row["input_drain_ns"] == 1000000
    d.probe.native_control.assert_called_once_with("next_draw", {"until_ms": 730}, if_state_seq=41, timeout=2.0)
    d._run_deterministic.assert_called_once()
    assert d._run_deterministic.call_args.kwargs["expected_stop"] == draw


@pytest.mark.parametrize("fault", ["ack", "dispatch", "wait", "op", "origin", "end", "clock", "state", "image"])
def test_uncertain_draw_closes_without_retry(native, fault):
    d = native
    end = d._wait_deterministic.return_value
    if fault == "ack":
        d.probe.native_control.return_value["draw_from"] = 8
    elif fault == "dispatch":
        d.probe.native_control.side_effect = RustDOSProbeError("reply lost")
    elif fault == "wait":
        d._wait_deterministic.side_effect = TimeoutError("deadline")
    elif fault == "op":
        end["stop"]["op"] = 41
    elif fault == "origin":
        end["stop"]["draw"]["from"] = 8
    elif fault == "end":
        end["stop"]["draw"]["to"] = 11
    elif fault == "clock":
        end["activity"]["emulated_ns"] = 1
    elif fault == "state":
        end["state_seq"] = 41
    else:
        d._frame.return_value = _frame(42, 10)
    with pytest.raises((RustDOSProbeError, TimeoutError)):
        d.advance_frames()
    assert d.closed
    d.probe.native_control.assert_called_once()
    d._run_deterministic.assert_not_called()


@pytest.mark.parametrize("reason,count", [("time", 9), ("breakpoint", 10), ("draw", 11), ("draw", 8)])
def test_confirmed_early_stop_is_inspectable(native, reason, count):
    d = native
    end = d._wait_deterministic.return_value
    end["stop"]["reason"] = reason
    end["activity"]["frames_drawn"] = end["stop"]["draw"]["to"] = count
    if reason == "time":
        end["activity"]["emulated_ns"] = end["stop"]["emu_ns"] = 730000000
    with pytest.raises(RustDOSProbeError) as exc:
        d.advance_frames()
    assert not d.closed and exc.value.result["status"] == end
    d._frame.assert_not_called()
    d._run_deterministic.assert_not_called()


def test_input_drain_cannot_extend_native_deadline(native):
    d = native
    start = _paused(41, 90, 9, 2)
    draw = d._wait_deterministic.return_value
    draw.update(input_queue=1, quiescent=False)
    draw["activity"]["emulated_ns"] = draw["stop"]["emu_ns"] = 730000000
    d._raw_status.side_effect = [start, start, draw]
    d._frame.return_value = _frame(42, 10)
    with pytest.raises(RustDOSProbeError, match="drain"):
        d.advance_frames()
    assert d.closed
    d._run_deterministic.assert_not_called()


def test_explicit_step_remains_step(native):
    native.probe.registers = Mock()
    native._draw_cpu = Mock(return_value={})
    native._draw_step = Mock(side_effect=RustDOSProbeError("step selected"))
    with pytest.raises(RustDOSProbeError, match="step selected"):
        native.advance_frames(sampling="step", max_steps=1)
    native.probe.native_control.assert_not_called()


@LIVE
@pytest.mark.parametrize("storage", ["full", "delta"])
def test_native_draw_replay(tmp_path, storage):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "PAINT.COM"
    binary.write_bytes(PAINT)
    with Project.create(tmp_path / "paint.fdb", binary, image="com") as project:
        with project.debugger(os.environ["FDISBULL_NATIVE_RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True, native_extensions=True) as d:
            assert d.run(guest_ms=100)["outcome"] == "guest_time"
            assert d.timeline_start(max_frames=2, storage_mode=storage)["native_next_draw"]

            def play():
                first = d.timeline_advance(inputs=[{"frame": 0, "edges": TAP}])["frames"][0]["native_frame"]
                observed = first["first_observed"]
                assert observed["input_queue"] and first["input_drain_ns"] > 0
                assert observed["frame_sha256"] != first["frame_sha256"]
                for obs, expected in (("checkpoint", first), ("first_observed", observed)):
                    image = d.timeline_image(observation=obs)["metadata"]
                    assert image["frame_sha256"] == expected["frame_sha256"]
                    assert image["current_machine"] == (obs == "checkpoint")
                rows = [first, d.timeline_advance()["frames"][0]["native_frame"]]
                for row in rows:
                    assert row["sampling"] == "next_draw" and not row["exact_renderer_boundary"]
                    assert row["draw_observation"]["native_draw"] == {
                        "from": row["frames_drawn_before"], "to": row["frames_drawn_before"] + 1}
                assert d.memory("1000:0102", length=1)["hex"] == "61"
                return [(r["guest_stop_ns"], r["frame_sha256"], r["first_observed"]["frame_sha256"],
                         r["first_observed"]["icount"]) for r in rows]

            first = play()
            assert d.timeline_rewind(2)["restored"]["display_verified"]
            assert play() == first


@LIVE
@pytest.mark.parametrize("watch", [False, True])
def test_native_draw_interruption(tmp_path, watch):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "WRITE.COM"
    binary.write_bytes(bytes.fromhex("c6 06 0a 01 2a b8 07 4c cd 21 00"))
    with Project.create(tmp_path / "interrupt.fdb", binary, image="com") as project:
        with project.debugger(os.environ["FDISBULL_NATIVE_RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True, native_extensions=True) as d:
            if watch:
                d.watchpoint("1000:010A")
            d.timeline_start()
            with pytest.raises(RustDOSProbeError) as exc:
                d.timeline_advance()
            stop = exc.value.result["status"]["stop"]
            assert "draw" in stop and stop["reason"] == ("watchpoint" if watch else "program_exit")
            assert d.status()["stop"]["op"] == stop["op"]
            assert not d.timeline_status()["valid"]
