"""Guest millisecond boundaries in Rust-DOS deterministic mode."""

import time

from .rust_dos_probe import RustDOSProbeError


class RustDOSDeterministicMixin:
    """Run to the requested guest millisecond boundary or an earlier stop."""

    def _run_deterministic(self, *, guest_ms, timeout_ms, fast_forward):
        initial = self._raw_status()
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
        deadline = started + timeout_ms / 1000
        try:
            ack = self.probe._json_request(
                "POST", "/api/control/resume", {"until_ms": target},
                timeout=min(2.0, timeout_ms / 1000))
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

        outcome = "guest_time" if reason == "time" else self._stop_outcome(status, "timeout")
        result = {
            "run": self.run_id, "backend": "rust-dos", "op": op,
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
        self._describe_run_stop(result)
        self._event("run", result)
        return result

    def _wait_deterministic(self, op, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return self._paused_status()
        try:
            stop = self.probe._json_request(
                "GET", f"/api/control/wait?op={op}&timeout_ms={int(remaining * 1000)}",
                timeout=remaining, accept=(200, 504))
        except RustDOSProbeError:
            if time.monotonic() < deadline:
                raise
            return self._paused_status()
        if type(stop.get("op")) is not int or stop["op"] != op or "superseded_by" in stop:
            raise RustDOSProbeError("Rust-DOS waited for a different operation")
        if stop.get("error") == "timed out waiting for the stop":
            return self._paused_status()
        if stop.get("paused") is not True or stop.get("error"):
            raise RustDOSProbeError("Rust-DOS did not confirm a timed stop")
        # The op result is historical. Check that the same stop is still live.
        status = self.probe.status(timeout=2.0)
        if (type(stop.get("stop_seq")) is not int or status.get("stop_seq") != stop["stop_seq"]
                or (status.get("stop") or {}).get("reason") != stop.get("reason")):
            raise RustDOSProbeError("Rust-DOS stop changed after the timed resume")
        return status
