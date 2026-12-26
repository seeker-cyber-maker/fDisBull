"""Guest-time control, operation identity, and native replay evidence."""

import os
import time
from unittest.mock import Mock

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.rust_dos_deterministic import wait_for_operation
from fdisbull.rust_dos_probe import RustDOSProbeError


def paused(ns, reason="time", op=8):
    return {"paused": True, "activity": {"emulated_ns": ns}, "deterministic": {"input_tick_ms": 10},
            "stop": {"op": op, "reason": reason}, "stop_seq": 20}


@pytest.fixture
def timed():
    session = object.__new__(RustDOSSession)
    session.run_id = "det"
    session.deterministic = True
    session.closed = False
    session._event = Mock()
    session._close_after_error = Mock()
    session.probe = Mock()
    session.probe.status.side_effect = [paused(505650, "program_start", 2), paused(1000050)]
    session._paused_status = Mock(return_value=paused(700000, "request"))
    return session


ACK = {"ok": True, "paused": False, "op": 8}
STOP = {"paused": True, "op": 8, "stop_seq": 20, "reason": "time"}


@pytest.mark.parametrize("kind", ["draw", "retrace"])
@pytest.mark.parametrize("fault", [None, "operation", "historical", "typed", "omitted", "clock"])
def test_native_frame_wait_matches_the_actual_paused_operation(timed, kind, fault):
    record = {"seq": 20, "op": 8, "reason": kind, "icount": 100, kind: {"from": 0, "to": 1}}
    live = dict(STOP, reason=kind, stop=record, icount=100)
    historical = dict(live, stop=dict(record))
    if fault == "operation":
        historical["stop"]["op"] = 9
    elif fault in ("typed", "historical"):
        historical["stop"][kind] = {"from": 0, "to": True if fault == "typed" else 2}
    elif fault == "omitted":
        del historical["stop"]
    elif fault == "clock":
        historical["icount"] = 99
    timed.probe.status.side_effect = [live]
    timed.probe._json_request.return_value = historical

    def wait():
        return wait_for_operation(timed.probe, 8, time.monotonic() + 5, timed._paused_status)

    if fault is None:
        assert wait() == live
    else:
        with pytest.raises(RustDOSProbeError, match="stop changed"):
            wait()
    timed.probe._json_request.assert_called_once()
    timed._paused_status.assert_not_called()


def test_guest_boundary_and_elapsed_time(timed):
    timed.probe._json_request.side_effect = [ACK, STOP]
    result = timed.run(guest_ms=1, fast_forward=True)
    assert result["outcome"] == "guest_time"
    assert result["guest_elapsed_ms"] == 0.4944
    assert result["until_ms"] == 1 and result["guest_boundary_delta_ns"] == 50
    assert result["fast_forward_requested"] and not result["fast_forward_effective"]
    resume, wait = timed.probe._json_request.call_args_list
    assert resume.args == ("POST", "/api/control/resume", {"until_ms": 1})
    assert wait.args[1].startswith("/api/control/wait?op=8&timeout_ms=")


def test_expired_worker_fallback_never_resumes_the_owner(timed, monkeypatch):
    from fdisbull import rust_dos_acceleration

    now = [100.0]

    def rejected(*args):
        now[0] += 2.0
        return None, None, dict(method="ordinary", reason="file_check_unavailable")

    monkeypatch.setattr(rust_dos_acceleration, "accelerated_interval", rejected)
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    with pytest.raises(TimeoutError, match="before resume"):
        timed.run(guest_ms=500, timeout_ms=1000, fast_forward=True)
    timed.probe._json_request.assert_not_called()
    timed._paused_status.assert_not_called()


@pytest.mark.parametrize("replies", [
    [{"ok": True, "paused": False}],
    [ACK, {**STOP, "op": 9}],
    [ACK, {**STOP, "stop_seq": None}],
    [ACK, {**STOP, "superseded_by": 9}],
    [ACK, {**STOP, "stop_seq": 19}],
    [ACK, {**STOP, "paused": False}],
    [ACK, RustDOSProbeError("transport failed")],
])
def test_unconfirmed_stop_never_claims_success(timed, replies):
    timed.probe._json_request.side_effect = replies
    with pytest.raises(RustDOSProbeError):
        timed.run(guest_ms=1)
    timed._paused_status.assert_called_once()
    timed._event.assert_not_called()


def test_host_timeout_requires_confirmed_pause(timed):
    timed.probe._json_request.side_effect = [ACK, {"op": 8, "error": "timed out waiting for the stop"}]
    result = timed.run(guest_ms=1000)
    assert result["outcome"] == "timeout" and result["timed_out"]
    assert result["guest_stop_ns"] == 700000


def test_ambiguous_resume_reaps_if_pause_fails(timed):
    timed.probe._json_request.side_effect = RustDOSProbeError("lost ack")
    timed._paused_status.side_effect = RustDOSProbeError("lost pause")
    with pytest.raises(RustDOSProbeError, match="lost ack"):
        timed.run(guest_ms=10)
    timed._close_after_error.assert_called_once()


def test_premature_time_stop_is_refused(timed):
    timed.probe._json_request.side_effect = [ACK, STOP]
    with pytest.raises(RustDOSProbeError, match="guest clock"):
        timed.run(guest_ms=2)


native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")


@native
def test_native_deterministic_replay(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "LOOP.COM"
    # Count loops in CX. Poll BIOS INT 16h, consume available keys into DX.
    binary.write_bytes(bytes.fromhex("41 b401 cd16 74f9 b400 cd16 89c2 ebf1"))
    runs = []
    with Project.create(tmp_path / "test.fdb", binary, image="com") as project:
        for _ in range(2):
            with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                                  deterministic=True) as session:
                def advance(ms):
                    result = session.run(guest_ms=ms)
                    assert result["outcome"] == "guest_time"
                    assert result["op"] == result["status"]["stop"]["op"]
                    assert result["guest_boundary_delta_ns"] >= 0
                    regs = session.registers()
                    return (result["guest_stop_ns"], result["status"]["icount"],
                            result["status"]["cs_ip"], regs["cx"], regs["dx"])

                first = advance(1)
                second = advance(16)
                assert second[0] // 1_000_000 == first[0] // 1_000_000 + 16
                state = session.save_state()
                for replay in (False, True):
                    if replay:
                        session.load_state(state["artifact"])
                    key = session.keyboard_press("a")
                    assert key["held"] and key["queued"] > 0 and not key["delivered"]
                    with pytest.raises(ValueError):
                        session.save_state()
                    early = advance(3)
                    late = advance(70)
                    assert early[-1] == "0000" and late[-1] == "1E61"
                    runs.append((first, second, early, late))
    assert len(set(runs)) == 1


@native
def test_native_exit_preempts_guest_time(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "END42.COM"
    binary.write_bytes(bytes.fromhex("b82a4c cd21"))
    with Project.create(tmp_path / "test.fdb", binary, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True) as session:
            result = session.run(guest_ms=100)
            assert result["outcome"] == "guest_exit"
            assert result["status"]["stop"]["exit"]["code"] == 42
            assert result["guest_boundary_delta_ns"] < 0


@native
def test_native_breakpoint_and_host_timeout(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "SPIN.COM"
    binary.write_bytes(bytes.fromhex("90 40 ebfd"))
    with Project.create(tmp_path / "test.fdb", binary, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True) as session:
            bp = session.breakpoint({
                "space": "segmented", "segment": session.registers()["cs"], "offset": "0101",
            })
            hit = session.run(guest_ms=100)
            assert hit["outcome"] == "breakpoint"
            assert hit["guest_boundary_delta_ns"] < 0
            session.delete_breakpoint(bp["breakpoint_id"])
            timeout = session.run(guest_ms=600000, timeout_ms=100)
            assert timeout["timed_out"] and timeout["status"]["paused"]
            assert session.run(guest_ms=1)["outcome"] == "guest_time"


def test_missing_history_does_not_interrupt_or_replay_the_resume(timed):
    from fdisbull.rust_dos_transfer import FrameHistory

    history = FrameHistory(41, 0)
    wait = {"op": 8, "error": "timed out waiting for the stop"}
    timed.probe._json_request.side_effect = [wait, STOP]
    timed.probe.frames.side_effect = RustDOSProbeError("missing optional window")
    timed.probe.status.side_effect = [paused(5000000000)]
    reached = wait_for_operation(timed.probe, 8, time.monotonic() + 3, timed._paused_status, history=history)
    assert reached["stop_seq"] == 20
    assert not history.valid and not history.finish(5000000000)["observed"]
    assert timed.probe._json_request.call_count == 2
    for call in timed.probe._json_request.call_args_list:
        assert call.args[0] == "GET" and call.args[1].startswith("/api/control/wait?op=8&")
    timed._paused_status.assert_not_called()
