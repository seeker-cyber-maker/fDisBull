"""Choose owner pacing on opted-in forks or a bounded game profile on stock.

The stock debug server cannot toggle the pacer. Its game profile can ask
for a fast wait without injecting keys. Scope that profile to one worker
so a breakpoint or timeout never leaves the live emulator in fast mode.
"""

import hashlib
import tempfile
import time
import uuid
from pathlib import Path

from .memory_search_runtime import _locked
from .operation_budget import request_deadline
from .rust_dos_probe import RustDOSProbe, RustDOSProbeError
from .rust_dos_handles import file_handles, possibly_cached, restored_files
from .rust_dos_transfer import FrameHistory, snapshot


MIN_GUEST_MS = 500  # Allow startup and at least two complete 130 ms fast batches.
MAX_GUEST_MS = 600000
_REQUIRED = {"strict_match", "check_files", "if_state_seq", "ops", "program_stops", "until_ms"}


def _input_complete(session):
    """A zero native queue can still have a pending input operation.

    The server counts scans and waits, excluding each request's final End.
    A strict load cancels pending Ends. The native input stream is FIFO, so
    delivery of the most recent owned request also drains all preceding Ends.
    """
    operations = getattr(session, "_input_ops", {})
    if not operations:
        return True
    op = next(reversed(operations))
    if type(op) is not int or op <= 0:
        return False
    try:
        record = session.probe._json_request("GET", f"/api/ops/{op}", timeout=2.0)
    except RustDOSProbeError:
        # Missing or evicted evidence cannot establish delivery.
        return False
    end = record.get("end")
    return (type(record.get("op")) is int and record["op"] == op
            and record.get("kind") == "input" and record.get("state") == "done"
            and record.get("error") is None and record.get("superseded_by") is None
            and isinstance(end, dict) and end.get("type") == "input_delivered"
            and type(end.get("cause")) is int and end["cause"] == op)


def _ineligible(session, initial, guest_ms, timeout_ms):
    """An unsupported fast request still gets the ordinary deterministic run."""
    if not getattr(session, "_history", False):
        return "no_project"
    if timeout_ms < 1000:
        return "startup_budget"
    if (initial.get("quiescent") is not True or initial.get("input_queue") != 0
            or initial.get("cpu_mode") not in ("v86", "real")
            or initial.get("program", "").casefold() != session.target.casefold()
            or initial.get("cycles_per_ms") != 10000):
        return "guest_context"
    # A breakpoint can stop an ordinary timed resume before its target.
    # The owner retains that target until the next resume replaces it. A
    # strict load would instead clear the target and fail the reset check.
    timing = initial.get("deterministic") or {}
    if timing.get("until_ms") is not None or timing.get("until_wait") is not None:
        return "retained_target"
    if any(getattr(session, key, None) for key in (
            "_hooks", "_access_points", "_layers", "_keyboard_leases", "_mouse_leases",
            "_runtime_bindings", "_frame_timeline", "_rewind_history", "_cpu_delta_history",
            "_spatial_guard_active", "_spatial_guard_failed", "_frame_pending_ops", "_frame_input_ops")):
        return "live_controls"
    if initial.get("watchpoints") != 0 or (initial.get("trace") or {}).get("total_recorded") != 0:
        return "watch_or_trace"
    if session.probe._request_deadline is not None and session.probe._request_deadline - time.monotonic() < 1:
        return "startup_budget"
    # Even a game profile with an inert label would execute this file
    # when the second emulator boots. Leave that program in its owner.
    if any(p.name.rstrip(". ").casefold() == "autoexec.bat" for p in session.game_dir.iterdir()):
        return "startup_batch"
    reason = _observer(session.probe, initial)
    if reason is not None:
        return reason
    return None if _input_complete(session) else "unconfirmed_input"


def _observer(probe, initial):
    features = probe._json_request("GET", "/api/version", timeout=2.0).get("features")
    if (not isinstance(features, list) or not all(isinstance(f, str) for f in features)
            or not _REQUIRED.issubset(features)):
        return "missing_features"

    def current(reply):
        return (reply.get("state_seq") == initial["state_seq"]
                and reply.get("stop_seq") == initial["stop_seq"])

    # The native logger and profiler are local observers. Their absence
    # has explicit error responses on stock 1.10. Other replies generally
    # mean a controller is collecting data in the primary process.
    for path, status, disabled, reason in (
            ("/api/ports?last_n=1", 400, "the port log is off", "port_log"),
            ("/api/profile?format=json", 404, "no profile", "cpu_profile")):
        check = probe._json_request("GET", path, timeout=2.0, accept=(200, status))
        if not current(check) or not str(check.get("error", "")).startswith(disabled):
            return reason
    if "entry_capture" in features:
        capture = probe._json_request("GET", "/api/capture", timeout=2.0)
        if capture.get("armed") is not False or not current(capture):
            return "entry_capture"
    if "coverage" in features:
        coverage = probe._json_request("GET", "/api/coverage?limit=1", timeout=2.0)
        if (not current(coverage) or coverage.get("enabled") is not False
                or coverage.get("executed") != 0 or coverage.get("pages") != 0):
            return "coverage"
    return None


def _save(session, probe, path, stop):
    reply = probe.save_state(path, if_state_seq=stop["state_seq"])
    if (reply.get("saved") != str(path) or reply.get("error") or not path.stat().st_size
            or reply.get("seq") != stop["seq"] + 1
            or any(reply.get(k) != stop[k] for k in ("state_seq", "stop_seq"))):
        raise RustDOSProbeError("Unconfirmed transfer save")
    return session._checked_drive(reply)


def _restore(session, probe, path, media, points, previous, *, previous_count):
    reply = probe.load_state(path, strict_match=True, if_state_seq=previous["state_seq"])
    if session._checked_drive(reply) != media or reply.get("differences"):
        raise RustDOSProbeError("Worker checkpoint media changed")
    # Input queues and breakpoint edits can leave state_seq unchanged.
    # Check the entire reset and the three events of a strict paused load
    # (state_loaded, debugger_reset, paused) before accepting it.
    reset = reply.get("debugger_reset") or {}
    counts = dict(breakpoints=previous_count, held_keys=0, input=0, overrides=0,
                  watchpoints=0, pause_waits=0)
    if (reply.get("seq") != previous["seq"] + 3
            or reply.get("seq") != reply.get("stop_seq") or reply.get("seq") != reply.get("state_seq")
            or reset.get("break_on") != ["program_exit"]
            or any(type(reset.get(k)) is not int or reset[k] != v for k, v in counts.items())
            or any(reset.get(k) is not False for k in ("run", "run_to", "step", "until_ms", "until_wait"))):
        raise RustDOSProbeError("Unexpected controller state cleared by transfer")
    probe.arm_exit_stop()
    for point in points:
        probe.add_breakpoint(point)
    check = probe.breakpoints()
    if (check.get("program_exit") is not True or sorted(check.get("breakpoints", [])) != points
            or check.get("once") != [] or check.get("exceptions") != []):
        raise RustDOSProbeError("Could not rearm the transferred execution points")
    return restored_files(probe, reply.get("req"))


def _handle_check(source, target, expected, loaded, deadline):
    if loaded is None:
        return "file_check_unavailable"
    if not loaded:
        return "file_handle_mismatch"
    current = file_handles(source, deadline)
    restored = file_handles(target, deadline)
    if current is None or restored is None:
        return "file_check_unavailable"
    if current == expected == restored:
        return None
    # Rust-DOS keeps up to eight written, closed files for one host second.
    # Never drop an entry by inference: verify it actually expired on the
    # paused source, and every other descriptor still agrees on both sides.
    if not possibly_cached(expected, restored, source.game_dir):
        return "file_handle_mismatch"
    if current != restored:
        if current != expected or deadline - time.monotonic() < 1.25:
            return "file_handle_mismatch"
        time.sleep(1.05)
        current = file_handles(source, deadline)
        if current is None:
            return "file_check_unavailable"
        if current != restored or file_handles(target, deadline) != restored:
            return "file_handle_mismatch"
    return None


def _pause(probe):
    with probe.request_budget(None):
        probe.pause(timeout=2.0)
        return probe.status(timeout=2.0)


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Fast worker setup exhausted the run budget")
    return remaining


def _assert_held(session, initial, state, points):
    if (snapshot(session.probe, expected_stop=initial) != state
            or sorted(session._native_control_ids()) != points or _observer(session.probe, initial)):
        raise RustDOSProbeError("Original paused state changed during transfer")
    live = session._raw_status()
    if (any(live.get(k) != initial[k] for k in ("state_seq", "stop_seq", "icount"))
            or live.get("seq") != initial["seq"] + 1 or live.get("quiescent") is not True
            or live.get("input_queue") != 0 or live.get("paused") is not True):
        raise RustDOSProbeError("Original paused controls changed during transfer")
    return live


def _worker_result(session, probe, status, op, initial, target, points):
    stop = status.get("stop") or {}
    reason = stop.get("reason")
    if (status.get("paused") is not True or stop.get("op") != op or type(stop.get("op")) is not int
            or reason not in ("time", "request", "breakpoint", "program_exit")
            or reason == "breakpoint" and stop.get("breakpoint") not in points):
        raise RustDOSProbeError("Unconfirmed stop in accelerated run")
    ended = reason == "program_exit" and status.get("program") == ""
    if reason == "program_exit":
        event = stop.get("exit")
        if (not isinstance(event, dict) or not isinstance(event.get("name"), str)
                or not event["name"] or type(event.get("code")) is not int or not 0 <= event["code"] <= 255
                or any(type(event.get(k)) is not bool for k in ("resident", "aborted"))
                or ended and event["name"].casefold() != initial["program"].casefold()):
            raise RustDOSProbeError("Accelerated exit lacks native evidence")
    state = snapshot(probe, allow_ended=ended, allow_mode_change=True, expected_stop=status)
    end = state["guest_ns"]
    if (end < initial["guest_ns"] or reason == "time" and end < target * 1_000_000
            or state["cycles_per_ms"] != initial["cycles_per_ms"]
            or state["icount"] < initial["icount"] or end != session._guest_ns(status)
            or state["icount"] != status["icount"] or state["cs_ip"] != status["cs_ip"]):
        raise RustDOSProbeError("Worker stop and checkpoint boundary disagree")
    return state, ended


@_locked
def accelerated_interval(session, initial, guest_ms, timeout_ms, target, deadline):
    """Return the live stop, execution stop and pacing receipt."""
    from .rust_dos_deterministic import wait_for_operation
    from .rust_dos_native_pacing import eligible, native_interval

    if eligible(session, initial):
        return native_interval(session, initial, target, deadline)
    if not MIN_GUEST_MS <= guest_ms <= MAX_GUEST_MS:
        return None, None, dict(method="ordinary", reason="guest_interval")
    probe = session.probe
    if probe._request_deadline is not None:
        deadline = min(deadline, probe._request_deadline)
    deadline = min(deadline, request_deadline(session, timeout_ms))
    dispatched = False
    try:
        with probe.request_budget(deadline):
            skip = _ineligible(session, initial, guest_ms, timeout_ms)
            if skip is not None:
                return None, None, dict(method="ordinary", reason=skip)
            points = sorted(session._native_control_ids())
            executable = probe.executable
            if (hashlib.sha256(executable.read_bytes()).hexdigest() != session.metadata["emulator_sha256"]
                    or hashlib.sha256((session.game_dir / session.target).read_bytes()).hexdigest()
                    != session.metadata["source_sha256"]):
                raise RustDOSProbeError("Fast worker launch identity changed")
            original_files = file_handles(probe, deadline)
            if original_files is None:
                return None, None, dict(method="ordinary", reason="file_check_unavailable")
            begin = snapshot(probe, expected_stop=initial)
            if (begin["guest_ns"] != session._guest_ns(initial) or begin["icount"] != initial["icount"]
                    or begin["program"] != initial["program"]):
                raise RustDOSProbeError("Fast transfer initial stop changed")
        with tempfile.TemporaryDirectory(prefix="fdisbull-interval-") as directory:
            root = Path(directory).resolve()
            if session.game_dir in root.parents:
                raise ValueError("Fast worker checkpoints must stay outside game_dir")
            origin, result = root / "before.state", root / "after.state"
            with probe.request_budget(deadline):
                initial_media = _save(session, probe, origin, initial)
            worker = RustDOSProbe(executable, session.game_dir, deterministic=True,
                                  real_mode=session.real_mode, launch_fast_ms=guest_ms,
                                  boot_timeout=min(30, _remaining(deadline)))
            with worker:
                with worker.request_budget(deadline), probe.request_budget(deadline):
                    worker.wait_ready(timeout=_remaining(deadline))
                    # The wait belongs to a game profile. A cold load without
                    # the initial entry stop does not engage its input queue.
                    worker.start_program(session.target, timeout=_remaining(deadline))
                    loaded = _restore(session, worker, origin, initial_media, points, worker.status(),
                                      previous_count=0)
                    reason = _handle_check(probe, worker, original_files, loaded, deadline)
                    _assert_held(session, initial, begin, points)
                    if reason:
                        return None, None, dict(method="ordinary", reason=reason)
                    ready = worker.status()
                    if snapshot(worker, expected_stop=ready) != begin:
                        raise RustDOSProbeError("Worker differs from original before resume")
                    history = FrameHistory(worker.frames(after=0)["count"], begin["guest_ns"])
                    current = worker.status()
                    if (any(current[k] != ready[k] for k in ("state_seq", "stop_seq", "seq"))
                            or current.get("input_queue") != 0 or current.get("quiescent") is not True):
                        raise RustDOSProbeError("Worker changed before resume")
                    state_seq = current["state_seq"]
                    allowance = min(2.0, _remaining(deadline))
                    # An ambiguous resume may have affected mounted files.
                    # Once issued, never resume the original as a fallback.
                    dispatched = True
                    ack = worker._json_request("POST", "/api/control/resume", {"until_ms": target},
                                               timeout=allowance, if_state_seq=state_seq)
                    op = ack.get("op")
                    if (ack.get("ok") is not True or ack.get("paused") is not False
                            or type(op) is not int or op <= 0):
                        raise RustDOSProbeError("Unconfirmed accelerated resume")
                # Long intervals can outlive the native frame history ring.
                # Query the same operation without a second resume or pause.
                stopped = wait_for_operation(worker, op, deadline, lambda: _pause(worker),
                                             history=history if guest_ms > 10_000 else None)
                # The run deadline bounds execution. Pause, validation,
                # transfer back and process cleanup have a separate bound.
                cleanup = time.monotonic() + 15
                with worker.request_budget(cleanup):
                    end, ended = _worker_result(session, worker, stopped, op, begin, target, points)
                    history.collect(worker, timeout=2.0)
                    observed = history.finish(end["guest_ns"])
                    media = _save(session, worker, result, stopped)
                    result_files = file_handles(worker, cleanup)
                    if result_files is None:
                        raise RustDOSProbeError("Cannot verify accelerated worker file handles")
                with probe.request_budget(cleanup), worker.request_budget(cleanup):
                    previous = _assert_held(session, initial, begin, points)
                    loaded = _restore(session, probe, result, media, points, previous, previous_count=len(points))
                    if _handle_check(worker, probe, result_files, loaded, cleanup):
                        raise RustDOSProbeError("Returned worker file handles failed verification")
                    if snapshot(worker, allow_ended=ended, allow_mode_change=True, expected_stop=stopped) != end:
                        raise RustDOSProbeError("Worker endpoint changed during transfer")
            if worker.returncode != 0:
                raise RustDOSProbeError("Accelerated worker did not exit normally")
            with probe.request_budget(cleanup):
                live = session._raw_status()
                final = snapshot(probe, allow_ended=ended, allow_mode_change=True, expected_stop=live)
                if (final != end or (live.get("stop") or {}).get("reason") != "load"
                        or sorted(session._native_control_ids()) != points):
                    raise RustDOSProbeError("Returned worker state failed verification")
                session._runtime_epoch = uuid.uuid4().hex
        evidence = dict(method="profile_worker", worker_reaped=True, worker_op=op,
                        worker_stop=stopped["stop"], batching=observed, frame_pages=history.pages, execution_points=points,
                        native_toggle=False, disk_restore=False, verified_transfers=2,
                        pacing_evidence="guest_batches" if observed["complete"] else "incomplete_frame_history",
                        initial_ram_sha256=begin["ram_sha256"], final_ram_sha256=final["ram_sha256"],
                        owner_stop_seq=live["stop_seq"], guest_cycles_per_ms=end["cycles_per_ms"])
        return live, stopped, evidence
    except BaseException as error:
        if dispatched:
            session._close_after_error(error)
        raise
