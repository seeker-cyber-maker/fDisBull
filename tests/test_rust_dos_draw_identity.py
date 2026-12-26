"""Offline stop-replacement faults around deterministic draws and capture."""

from contextlib import nullcontext
from hashlib import sha256
from types import SimpleNamespace
import time
from unittest.mock import Mock

import pytest

from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.rust_dos_probe import RustDOSProbeError


def _paused(seq, ms, count, queue=0):
    return dict(paused=True, program="LOOP.COM", deterministic={"emulated_ms": ms},
                state_seq=seq, stop_seq=seq, cpu_mode="real", cs_ip="1000:0100", icount=ms * 100,
                input_queue=queue, quiescent=queue == 0, stop=dict(op=seq, reason="time"),
                video=dict(mode=19, frame=dict(width=1, height=1)),
                activity=dict(emulated_ns=ms * 1000000, frames_drawn=count))


def _frame(seq=41, count=9, **override):
    meta = dict(frame_id=seq, state_revision=seq, frames_drawn=count, video_mode=19,
                width=1, height=1, frame_sha256=sha256(b"abc").hexdigest())
    meta.update(override)
    return meta, b"abc"


@pytest.fixture
def session():
    d = object.__new__(RustDOSSession)
    d.probe = SimpleNamespace(_request_deadline=time.monotonic() + 30, request_budget=lambda _: nullcontext(),
                              close=Mock(), returncode=0)
    d._history = d.deterministic = True
    d._launch_alias = None
    d.closed = False
    d.metadata = {}
    d.version = {"id": 1}
    d.project = SimpleNamespace(transaction=lambda _: nullcontext(), db=Mock())
    d.run_id = "draws"
    d._event = Mock()
    d._disk_manifest = lambda: "unchanged"
    d._timeline_start_admit = lambda: None
    d._capture_native_checkpoint = Mock(return_value=dict(data=b"s", sha256=sha256(b"s").hexdigest(), metadata={}))
    d._raw_status = Mock(return_value=_paused(41, 90, 9))
    d._frame = Mock(return_value=_frame())
    return d


@pytest.mark.parametrize("changes", [
    dict(seq=42), dict(count=10), dict(video_mode=3),
])
def test_initial_checkpoint_cannot_retain_a_different_image(session, changes):
    session._frame.return_value = _frame(**changes)
    with pytest.raises(RustDOSProbeError, match="checkpoint"):
        session.timeline_start()
    assert not session.timeline_status()["active"]


def test_initial_pause_changed_after_pixels(session):
    def capture():
        session._raw_status.return_value = _paused(42, 91, 9)
        return _frame()
    session._frame.side_effect = capture
    with pytest.raises(RustDOSProbeError, match="checkpoint"):
        session.timeline_start()
    assert not session.timeline_status()["active"]


@pytest.mark.parametrize("cleanup_error", [False, True])
def test_close_releases_cached_draw_and_pending_receipts(session, cleanup_error):
    assert session.timeline_start()["current_cached"]
    session._frame_pending_ops = [7]
    session._frame_input_ops = [8]
    if cleanup_error:
        session.probe.close.side_effect = RuntimeError("cleanup failed")
        with pytest.raises(RuntimeError, match="cleanup failed"):
            session.close()
    else:
        session.close()
    status = session.timeline_status()
    assert not status["active"] and not status["valid"] and not status["current_cached"]
    assert status["retained_points"] == status["bytes_used"] == 0
    assert status["pending_input_receipts"] == session._frame_input_ops == []


def _timed(session, initial, reads, ends):
    session._raw_status.side_effect = [initial, *reads]
    session._wait_deterministic = Mock(side_effect=ends)
    session.probe._json_request = Mock(side_effect=[
        dict(op=stop["stop"]["op"], paused=False, ok=True) for stop in ends])
    session._frame.side_effect = [_frame(2, 10), _frame(4, 10)]
    session._frame_input_ops = [111]
    session.input_result = lambda op: dict(delivered=False, state="pending", native={})


@pytest.mark.parametrize("replacement", [
    _paused(3, 10, 10),  # An individually monotonic second resume would end 89 ms before the draw.
    _paused(3, 100, 10, 1),  # Same visible clock and image, different native stop.
    _paused(2, 100, 10, 0), _paused(2, 100, 11, 1),
    dict(_paused(2, 100, 10, 1), cs_ip="1000:0102"),
])
def test_draw_drain_refuses_discontinuous_stop_before_second_resume(session, replacement):
    start, first = _paused(1, 99, 9, 1), _paused(2, 100, 10, 1)
    last = _paused(4, replacement["deterministic"]["emulated_ms"] + 1, 10)
    _timed(session, start, [start, first, replacement, last], [first, last])
    with pytest.raises(RustDOSProbeError, match="Draw changed during timed draw sampling"):
        session._timeline_step()
    session.probe._json_request.assert_called_once()
    assert session._frame_input_ops == [111]


def test_draw_drain_tracks_each_intermediate_pause(session):
    start, first = _paused(1, 99, 9, 1), _paused(2, 100, 10, 1)
    middle, last = _paused(3, 101, 10, 1), _paused(4, 102, 10)
    _timed(session, start, [start, first, first, middle, last], [first, middle, last])
    result = session._timeline_step()
    assert result["completed"] and result["input_drain_ns"] == 2000000
    assert [call.kwargs["if_state_seq"] for call in session.probe._json_request.call_args_list] == [1, 2, 3]


def test_operator_pause_during_stock_timed_draw_keeps_its_reason(session):
    start, end = _paused(1, 99, 9), _paused(2, 100, 9)
    end["stop"]["reason"] = "request"
    _timed(session, start, [start], [end])
    with pytest.raises(RustDOSProbeError, match="interrupted by request"):
        session._timeline_step()
    event = session._event.call_args.args[1]
    assert event["outcome"] == "request" and not event["timed_out"]
    session.probe._json_request.assert_called_once()
    session._frame.assert_not_called()


def test_stock_timed_draw_wait_expired_before_the_client_paused(session):
    start, end = _paused(1, 99, 9), _paused(2, 100, 9)
    end["stop"]["reason"] = "request"
    _timed(session, start, [start], [end])
    del session._wait_deterministic
    session.probe._json_request.side_effect = [
        dict(op=2, paused=False, ok=True), dict(op=2, error="timed out waiting for the stop")]
    session._paused_status = Mock(return_value=end)
    with pytest.raises(RustDOSProbeError, match="interrupted by timeout"):
        session._timeline_step()
    event = session._event.call_args.args[1]
    assert event["outcome"] == "timeout" and event["timed_out"]
    assert event["status"]["stop"] == end["stop"]
    session._paused_status.assert_called_once_with()
    assert [call.args[0] for call in session.probe._json_request.call_args_list] == ["POST", "GET"]
    session._frame.assert_not_called()


def test_timed_draw_refuses_program_change(session):
    start = _paused(1, 99, 9)
    child = dict(_paused(2, 100, 10), program="CHILD.COM")
    _timed(session, start, [start, child], [child])
    with pytest.raises(RustDOSProbeError, match="program changed"):
        session._timeline_step()
    session._frame.assert_not_called()
