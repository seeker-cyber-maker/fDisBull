"""Guest millisecond boundaries in Rust-DOS deterministic mode."""

import time

from .operation_budget import request_deadline
from .rust_dos_native_fetch import _same
from .rust_dos_probe import RustDOSProbeError


def require_same_draw_stop(expected, current, operation):
    """Compare local pauses, excluding volatile host request metadata."""
    def identity(status):
        activity = status.get("activity") or {}
        video = status.get("video") or {}
        numbers = (status.get("state_seq"), status.get("stop_seq"), status.get("icount"),
                   status.get("input_queue"), activity.get("frames_drawn"), activity.get("emulated_ns"))
        if (status.get("paused") is not True or not status.get("cs_ip") or not status.get("cpu_mode")
                or not status.get("program") or any(type(n) is not int or n < 0 for n in numbers)):
            raise RustDOSProbeError(f"Draw changed during {operation} (missing paused CPU identity)")
        timing = status.get("deterministic")
        if not isinstance(timing, dict):
            timing = {}
        # The journal entry is immutable even as status requests
        # advance the server's request counter.
        return [numbers, status["cs_ip"], status["cpu_mode"], status["program"], video.get("mode"), video.get("frame"),
                status.get("instance"), status.get("display_latch"), status.get("frame_input"),
                status.get("stop"), timing.get("draw_from"), timing.get("retrace_from"),
                timing.get("until_ms")]

    if not _same(identity(expected), identity(current)):
        raise RustDOSProbeError(f"Draw changed during {operation}")


class RustDOSDeterministicMixin:
    """Run to the requested guest millisecond boundary or an earlier stop."""

    def _run_deterministic(self, *, guest_ms, timeout_ms, fast_forward, expected_stop=None):
        initial = self._raw_status()
        if expected_stop is not None:
            # A fresh clock alone cannot establish continuity with the prior
            # draw sample. The timed resume below also guards this state_seq.
            require_same_draw_stop(expected_stop, initial, "timed draw sampling")
        if initial.get("paused") is not True:
            raise ValueError("Pause before running to a deterministic guest time")
        self._check_program(initial)
        if not isinstance(initial.get("deterministic"), dict) or not initial["deterministic"]:
            raise RustDOSProbeError("Rust-DOS did not confirm deterministic mode")
        before = self._guest_ns(initial)
        # until_ms is an absolute boundary since power-on. Rounding up a
        # fractional instruction overrun would add a whole tick every slice.
        target = before // 1_000_000 + guest_ms
        started = time.monotonic()
        deadline = min(started + timeout_ms / 1000, request_deadline(self, timeout_ms))
        outer = getattr(self.probe, "_request_deadline", None)
        if isinstance(outer, (int, float)):
            deadline = min(deadline, outer)
        pacing = None
        status = None
        if fast_forward:
            from .rust_dos_acceleration import accelerated_interval
            status, execution_status, pacing = accelerated_interval(
                self, initial, guest_ms, timeout_ms, target, deadline)
        if status is None:
            allowance = deadline - time.monotonic()
            if allowance <= 0:
                raise TimeoutError("Deterministic run deadline expired before resume")
            try:
                ack = self.probe._json_request(
                    "POST", "/api/control/resume", {"until_ms": target},
                    timeout=min(2.0, allowance), if_state_seq=initial.get("state_seq"))
                op = ack.get("op")
                if (ack.get("ok") is not True or ack.get("paused") is not False
                        or type(op) is not int or op <= 0):
                    raise RustDOSProbeError("Rust-DOS did not acknowledge timed resume")
                status = self._wait_deterministic(op, deadline)
                stop = status.get("stop") or {}
                reason = stop.get("reason")
                if (status.get("paused") is not True or not status.get("deterministic")
                        or type(stop.get("op")) is not int or stop["op"] != op
                        or not isinstance(reason, str) or not reason):
                    raise RustDOSProbeError("Rust-DOS stop does not match the timed resume")
                after = self._guest_ns(status)
                if after < before or (reason == "time" and after < target * 1_000_000):
                    raise RustDOSProbeError("Rust-DOS returned an inconsistent guest clock")
            except BaseException as error:
                try:
                    self._paused_status()
                except Exception as cleanup_error:
                    error.add_note(f"Could not confirm pause: {cleanup_error}")
                    self._close_after_error(error)
                raise

            executed = status
        else:
            executed = execution_status
            reason = executed["stop"]["reason"]
            after = self._guest_ns(status)
        # An early operator pause and the client's timeout recovery
        # can both have the native stop reason "request".
        fallback = "timeout" if expected_stop is None or executed.get("client_wait_timed_out") else reason
        outcome = "guest_time" if reason == "time" else self._stop_outcome(executed, fallback)
        result = {
            "run": self.run_id, "backend": "rust-dos",
            "outcome": outcome, "state": "paused", "timed_out": outcome == "timeout",
            "deterministic": True, "until_ms": target,
            "guest_ms": guest_ms, "requested_guest_ms": guest_ms,
            "guest_start_ns": before, "guest_stop_ns": after,
            "guest_boundary_delta_ns": after - target * 1_000_000,
            "guest_elapsed_ms": (after - before) / 1_000_000,
            "host_elapsed_ms": round((time.monotonic() - started) * 1000, 3),
            "fast_forward_requested": fast_forward, "fast_forward_effective": False,
            "status": status, "hook_hits": [],
        }
        if pacing:
            result["acceleration"] = pacing
            if "batching" in pacing:
                result["fast_forward_effective"] = pacing["batching"]["observed"]
        if executed is status:
            result["op"] = executed["stop"]["op"]
        else:
            result["stop"] = executed["stop"]
            if outcome in ("guest_exit", "guest_tsr"):
                result["stop_reason"] = dict(kind=outcome, exit=executed["stop"]["exit"])
        self._describe_run_stop(result, observed=executed)
        self._execution_event("run", result)
        return result

    def _wait_deterministic(self, op, deadline):
        def pause_after_timeout():
            # Keep the server's own journal entry intact.
            return dict(self._paused_status(), client_wait_timed_out=True)

        return wait_for_operation(self.probe, op, deadline, pause_after_timeout)


def wait_for_operation(probe, op, deadline, pause, *, history=None):
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return pause()
        timeout_ms = int(remaining * 1000)
        sampling = history is not None and history.valid and timeout_ms > 250
        if sampling:
            timeout_ms = 250
        try:
            stop = probe._json_request(
                "GET", f"/api/control/wait?op={op}&timeout_ms={timeout_ms}",
                timeout=remaining, accept=(200, 504))
        except RustDOSProbeError:
            if time.monotonic() < deadline:
                raise
            return pause()
        if type(stop.get("op")) is not int or stop["op"] != op or "superseded_by" in stop:
            raise RustDOSProbeError("Rust-DOS waited for a different operation")
        if stop.get("error") != "timed out waiting for the stop":
            break
        remaining = deadline - time.monotonic()
        if not sampling or remaining <= 0:
            return pause()
        history.collect(probe, timeout=min(2.0, remaining))
    if stop.get("paused") is not True or stop.get("error"):
        raise RustDOSProbeError("Rust-DOS did not confirm a timed stop")
    # The op result is historical. Check that the same stop is still live.
    status = probe.status(timeout=2.0)
    if (type(stop.get("stop_seq")) is not int or status.get("stop_seq") != stop["stop_seq"]
            or (status.get("stop") or {}).get("reason") != stop.get("reason")):
        raise RustDOSProbeError("Rust-DOS stop changed after the timed resume")
    live = status.get("stop") or {}
    recorded = stop.get("stop") or {}
    if any(key in live or key in recorded for key in ("fast_resume", "draw", "retrace")):
        if (not _same(recorded, live) or not _same(live.get("op"), op)
                or type(stop.get("icount")) is not int
                or not _same(stop["icount"], live.get("icount"))
                or not _same(stop["icount"], status.get("icount"))):
            raise RustDOSProbeError("Native stop changed after the operation")
    return status
