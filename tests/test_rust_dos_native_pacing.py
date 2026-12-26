"""Native deterministic pacing stays with the original paused owner."""

import os
from copy import deepcopy
from unittest.mock import Mock

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.rust_dos_probe import RustDOSProbeError
from fdisbull.rust_dos_transfer import snapshot


@pytest.fixture
def owner():
    session = object.__new__(RustDOSSession)
    session.deterministic = True
    session.run_id = "native"
    session.closed = False
    session._native_feature = Mock(return_value=True)
    session._event = Mock()
    session._close_after_error = Mock()
    session._paused_status = Mock()
    session.probe = Mock(_request_deadline=None, native_instance="0123456789abcdef")
    session.probe.native_control.return_value = dict(ok=True, op=8, paused=False, fast_resume_requested=True)
    start = dict(paused=True, quiescent=True, instance=session.probe.native_instance, icount=0,
                 program="LOOP.COM", state_seq=9,
                 stop_seq=7, deterministic=dict(until_ms=None), activity=dict(emulated_ns=2_500_000))
    counters = dict(activated_batches=1, released_batches=1, external_batches=0, advanced_ns=500_050)
    stop = dict(op=8, reason="time", seq=12, icount=1, emu_ns=3_000_050, fast_resume=counters)
    end = dict(start, icount=1, state_seq=12, stop_seq=12, stop=stop, activity=dict(emulated_ns=stop["emu_ns"]))
    session.probe.status.side_effect = [start, end]
    session.probe._json_request.return_value = dict(op=8, paused=True, stop_seq=12, reason="time", icount=1, stop=stop)
    return session, start, end


def test_short_owner_interval(owner):
    session, _, end = owner
    result = session.run(guest_ms=1, fast_forward=True)
    session._native_feature.assert_called_once_with("deterministic_fast_resume")
    call = session.probe.native_control.call_args
    assert call.args == ("fast_resume", {"until_ms": 3})
    assert call.kwargs["if_state_seq"] == 9 and 0 < call.kwargs["timeout"] <= 2
    assert result["op"] == 8 and result["native_stop"] == end["stop"]
    assert result["stop"]["source"] == "owner" and result["outcome"] == "guest_time"
    assert result["fast_forward_effective"] and result["guest_boundary_delta_ns"] == 50
    receipt = result["acceleration"]
    assert receipt["method"] == "native_fast_resume" and receipt["verified_transfers"] == 0
    assert receipt["owner_stop_seq"] == 12
    assert receipt["batching"] == dict(end["stop"]["fast_resume"], observed=True, complete=True)
    session._close_after_error.assert_not_called()


@pytest.mark.parametrize("condition", ["ordinary", "missing", "disabled", "busy", "unguarded", "stale"])
def test_preserves_ordinary_short_run(owner, condition):
    session, start, end = owner
    if condition == "missing":
        session._native_feature = None
    if condition == "disabled":
        session._native_feature.return_value = False
    if condition == "busy":
        start["quiescent"] = False
    if condition == "unguarded":
        start["state_seq"] = None
    if condition == "stale":
        start["stop_seq"] = 10
    del end["stop"]["fast_resume"]
    session.probe._json_request.side_effect = [dict(ok=True, paused=False, op=8),
                                                session.probe._json_request.return_value]
    result = session.run(guest_ms=1, fast_forward=condition != "ordinary")
    assert not result["fast_forward_effective"]
    assert session.probe._json_request.call_args_list[0].args[1] == "/api/control/resume"
    session.probe.native_control.assert_not_called()


@pytest.mark.parametrize("external", [0, 1])
def test_no_owner_pacing_claim_without_owned_progress(owner, external):
    session, _, end = owner
    end["stop"]["fast_resume"].update(activated_batches=0, released_batches=0,
                                      external_batches=external, advanced_ns=0)
    result = session.run(guest_ms=1, fast_forward=True)
    assert not result["fast_forward_effective"]
    assert not result["acceleration"]["batching"]["complete"]
    assert not result["acceleration"]["native_toggle"]
    session._close_after_error.assert_not_called()


def test_timeout_before_first_batch_keeps_confirmed_pause(owner):
    session, start, end = owner
    end["activity"] = start["activity"]
    end["stop"]["icount"] = end["icount"] = start["icount"]
    end["stop"].update(reason="request", emu_ns=2_500_000)
    end["stop"]["fast_resume"].update(activated_batches=0, released_batches=0, advanced_ns=0)
    session.probe._json_request.return_value = dict(op=8, error="timed out waiting for the stop")
    session._paused_status.return_value = end
    result = session.run(guest_ms=3000, fast_forward=True)
    assert result["timed_out"] and not result["fast_forward_effective"]
    assert result["native_stop"]["reason"] == "request"
    session._paused_status.assert_called_once()
    session._close_after_error.assert_not_called()


@pytest.mark.parametrize("part,changes", [
    ("ack", dict(fast_resume_requested=False)), ("ack", dict(op=True)),
    ("wait", dict(superseded_by=9)), ("wait", dict(stop_seq=11)),
    ("wait", dict(stop=dict(op=8, seq=11, reason="time"))),
    ("status", dict(instance="other")), ("status", dict(state_seq=13)),
    ("status", dict(deterministic=dict(until_ms=3))), ("status", dict(paused=False)),
    ("status", dict(deterministic=dict(until_ms=None, retrace_from=0))),
    ("status", dict(deterministic=dict(until_ms=None, draw_from=0))),
    ("stop", dict(op=7)), ("stop", dict(seq=9)), ("stop", dict(emu_ns=3_000_000)),
    ("stop", dict(draw={"from": 1, "to": 2})), ("stop", dict(retrace={"single": True})),
    ("stop", dict(fast_resume=None)), ("pacer", dict(activated_batches=True)),
    ("pacer", dict(released_batches=0)), ("pacer", dict(external_batches=-1)),
    ("pacer", dict(advanced_ns=500_051)), ("pacer", dict(advanced_ns=100)),
    ("pacer", dict(external_batches=2**64)),
])
def test_invalid_dispatch_evidence_reaps_without_retry(owner, part, changes):
    session, _, end = owner
    sections = dict(ack=session.probe.native_control.return_value, wait=session.probe._json_request.return_value,
                    status=end, stop=end["stop"], pacer=end["stop"]["fast_resume"])
    sections[part].update(changes)
    with pytest.raises(RustDOSProbeError):
        session.run(guest_ms=1, fast_forward=True)
    session._close_after_error.assert_called_once()
    session.probe.native_control.assert_called_once()
    assert all(c.args[0] == "GET" for c in session.probe._json_request.call_args_list)
    session._event.assert_not_called()


@pytest.mark.parametrize("fault", ["missing", "stale", "unnegotiated", "malformed", "negative", "bool", "absent"])
def test_invalid_native_identity_never_dispatches_or_falls_back(owner, fault):
    session, start, end = owner
    if fault == "missing":
        del start["instance"], end["instance"]
    elif fault == "stale":
        start["instance"] = end["instance"] = "fedcba9876543210"
    elif fault == "unnegotiated":
        session.probe.native_instance = None
    elif fault == "malformed":
        session.probe.native_instance = start["instance"] = end["instance"] = ""
    elif fault == "absent":
        del start["icount"]
    else:
        start["icount"] = False if fault == "bool" else -1
    with pytest.raises(RustDOSProbeError):
        session.run(guest_ms=1, fast_forward=True)
    session.probe.native_control.assert_not_called()
    session.probe._json_request.assert_not_called()
    session._close_after_error.assert_not_called()
    session._event.assert_not_called()


@pytest.mark.parametrize("part,count", [
    ("status", 2), ("status", True), ("status", 1.0), ("status", None),
    ("live", True), ("live", 1.0), ("live", None),
    ("historical", True), ("historical", 1.0), ("wait", True), ("wait", 2),
    ("all", -1), ("all", 2**64),
])
def test_conflicting_native_instruction_counts_reap_without_retry(owner, part, count):
    session, _, end = owner
    wait = session.probe._json_request.return_value
    wait["stop"] = deepcopy(end["stop"])
    rows = dict(status=end, live=end["stop"], wait=wait, historical=wait["stop"])
    for row in rows.values() if part == "all" else [rows[part]]:
        if count is None:
            del row["icount"]
        else:
            row["icount"] = count
    with pytest.raises(RustDOSProbeError):
        session.run(guest_ms=1, fast_forward=True)
    session.probe.native_control.assert_called_once()
    session._close_after_error.assert_called_once()
    assert [c.args[0] for c in session.probe._json_request.call_args_list] == ["GET"]
    session._event.assert_not_called()


def test_premature_time_stop_reaps_owner(owner):
    session, _, _ = owner
    with pytest.raises(RustDOSProbeError, match="guest clock"):
        session.run(guest_ms=2, fast_forward=True)
    session._close_after_error.assert_called_once()


def test_lost_ack_never_runs_again(owner):
    session, _, _ = owner
    session.probe.native_control.side_effect = RustDOSProbeError("lost ack")
    with pytest.raises(RustDOSProbeError, match="lost ack"):
        session.run(guest_ms=3000, fast_forward=True)
    session._close_after_error.assert_called_once()
    session.probe.native_control.assert_called_once()
    session.probe._json_request.assert_not_called()


def test_expired_before_dispatch_preserves_owner(owner):
    session, _, _ = owner
    session.probe._request_deadline = 0
    with pytest.raises(TimeoutError, match="before native resume"):
        session.run(guest_ms=1, fast_forward=True)
    session._close_after_error.assert_not_called()
    session.probe.native_control.assert_not_called()


native = pytest.mark.skipif(not os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN"), reason="needs native fork")


@native
def test_live_owner_interrupt_and_ordinary_continuation(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    program = game / "LOOP.COM"
    program.write_bytes(bytes.fromhex("40 43 ff060002 ebf8").ljust(258, b"\0"))
    with Project.create(tmp_path / "game.fdb", program, image="com") as project:
        trials = []
        for fast in (False, True):
            with project.debugger(os.environ["FDISBULL_NATIVE_RUST_DOS_BIN"], game, backend="rust-dos",
                                  deterministic=True, native_extensions=True) as session:
                process = session.probe.process
                bp = session.breakpoint(dict(space="segmented", segment=session.registers()["cs"], offset="0102"))
                hit = session.run(guest_ms=3000, fast_forward=fast)
                assert hit["outcome"] == "breakpoint" and hit["breakpoint_id"] == bp["breakpoint_id"]
                assert hit["stop"]["source"] == "owner"
                if fast:
                    assert hit["status"]["deterministic"]["until_ms"] is None
                    assert hit["acceleration"]["method"] == "native_fast_resume"
                session.delete_breakpoint(bp["breakpoint_id"])
                run = session.run(guest_ms=270, fast_forward=fast)
                assert run["outcome"] == "guest_time" and run["fast_forward_effective"] is fast
                if fast:
                    batches = run["acceleration"]["batching"]
                    assert batches["activated_batches"] == batches["released_batches"] >= 2
                    assert batches["advanced_ns"] == run["guest_stop_ns"] - run["guest_start_ns"]
                after = snapshot(session.probe)
                continuation = session.run(guest_ms=10)
                assert continuation["outcome"] == "guest_time"
                assert "fast_resume" not in continuation["native_stop"]
                assert session.probe.process is process and process.poll() is None
                trials.append((after, snapshot(session.probe)))
            assert process.returncode == 0
        assert trials[0] == trials[1]


@native
def test_live_exit_preempts_native_fast_resume(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    program = game / "EXIT.COM"
    program.write_bytes(bytes.fromhex("b82a4c cd21"))
    with Project.create(tmp_path / "game.fdb", program, image="com") as project:
        with project.debugger(os.environ["FDISBULL_NATIVE_RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True, native_extensions=True) as session:
            result = session.run(guest_ms=3000, fast_forward=True)
            assert result["outcome"] == "guest_exit" and result["guest_boundary_delta_ns"] < 0
            assert result["native_stop"]["exit"]["code"] == 42
            assert result["stop"]["source"] == "owner"
            assert result["acceleration"]["method"] == "native_fast_resume"
            assert result["status"]["deterministic"]["until_ms"] is None


@native
def test_live_lost_ack_closes_only_owner_without_replay(tmp_path, monkeypatch):
    game = tmp_path / "game"
    game.mkdir()
    program = game / "LOOP.COM"
    program.write_bytes(bytes.fromhex("40 ebfd"))
    with Project.create(tmp_path / "game.fdb", program, image="com") as project:
        with project.debugger(os.environ["FDISBULL_NATIVE_RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True, native_extensions=True) as session:
            process = session.probe.process
            control = session.probe.native_control
            requests = []

            def lose_reply(action, *args, **kwargs):
                requests.append(action)
                control(action, *args, **kwargs)
                raise RustDOSProbeError("lost native ack")

            monkeypatch.setattr(session.probe, "native_control", lose_reply)
            with pytest.raises(RustDOSProbeError, match="lost native ack"):
                session.run(guest_ms=500, fast_forward=True)
            assert requests == ["fast_resume"]
            assert session.closed and process.poll() is not None
            assert not project._live_debuggers
