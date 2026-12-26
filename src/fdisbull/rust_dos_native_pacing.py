"""Single-process deterministic pacing with operation-scoped evidence."""

import time

from .rust_dos_probe import RustDOSProbeError, _valid_instance
from .rust_dos_transfer import _u64


def eligible(session, initial):
    """Only a guarded, quiescent owner may replace the stock route."""
    feature = getattr(session, "_native_feature", None)
    return (initial.get("paused") is True and initial.get("quiescent") is True
            and initial.get("op") is None and isinstance(initial.get("deterministic"), dict)
            and bool(initial["deterministic"])
            and type(initial.get("state_seq")) is int and type(initial.get("stop_seq")) is int
            and initial["state_seq"] >= initial["stop_seq"] > 0
            and callable(feature) and feature("deterministic_fast_resume") is True)


def _receipt(session, initial, status, op, target):
    stop = status.get("stop")
    timing = status.get("deterministic")
    seq = status.get("stop_seq")
    if (status.get("paused") is not True or status.get("op") is not None
            or status.get("instance") != initial["instance"]
            or getattr(session.probe, "native_instance", None) != initial["instance"]
            or not _u64(seq) or seq <= initial["state_seq"]
            or type(status.get("state_seq")) is not int or status["state_seq"] != seq
            or not isinstance(stop, dict) or type(stop.get("seq")) is not int or stop["seq"] != seq
            or not _u64(stop.get("icount")) or not _u64(status.get("icount"))
            or stop["icount"] != status["icount"] or status["icount"] < initial["icount"]
            or type(stop.get("op")) is not int or stop["op"] != op
            or not isinstance(stop.get("reason"), str) or not stop["reason"]
            or stop.get("draw") is not None or stop.get("retrace") is not None
            or not isinstance(timing, dict) or "until_ms" not in timing or timing["until_ms"] is not None
            or timing.get("draw_from") is not None or timing.get("retrace_from") is not None):
        raise RustDOSProbeError("Unconfirmed native fast resume stop")
    after = session._guest_ns(status)
    elapsed = after - session._guest_ns(initial)
    if (type(stop.get("emu_ns")) is not int or stop["emu_ns"] != after or elapsed < 0
            or stop["reason"] == "time" and after < target * 1_000_000):
        raise RustDOSProbeError("Inconsistent native fast resume guest clock")

    fast = stop.get("fast_resume")
    keys = ("activated_batches", "released_batches", "advanced_ns", "external_batches")
    if not isinstance(fast, dict) or any(not _u64(fast.get(k)) for k in keys):
        raise RustDOSProbeError("Missing native pacing counters")
    owned, released, advanced, external = (fast[k] for k in keys)
    if (owned != released or advanced > elapsed or (not owned and advanced)
            or (owned and not external and advanced != elapsed)):
        raise RustDOSProbeError("Inconsistent native pacing counters")
    # An interrupt can precede the first batch. A hotkey or profile can
    # independently own the pacer. Neither establishes debugger pacing.
    complete = external == 0 and advanced == elapsed
    batching = dict(activated_batches=owned, released_batches=released, advanced_ns=advanced,
                    external_batches=external, complete=complete, observed=complete and advanced > 0)
    return dict(method="native_fast_resume", native_toggle=owned > 0, verified_transfers=0,
                owner_stop_seq=seq, pacing_evidence="native_batches", batching=batching)


def native_interval(session, initial, target, deadline):
    allowance = deadline - time.monotonic()
    if allowance <= 0:
        raise TimeoutError("Deterministic run deadline expired before native resume")
    # A mismatched owner must not receive either resume. Refuse before
    # dispatch, outside the cleanup path for an uncertain mutation.
    instance = getattr(session.probe, "native_instance", None)
    if (not _valid_instance(instance) or initial.get("instance") != instance
            or not _u64(initial.get("icount"))):
        raise RustDOSProbeError("Unconfirmed native fast resume owner")
    try:
        ack = session.probe.native_control("fast_resume", {"until_ms": target},
                                           if_state_seq=initial["state_seq"], timeout=min(2.0, allowance))
        op = ack.get("op")
        if (ack.get("ok") is not True or ack.get("paused") is not False
                or ack.get("fast_resume_requested") is not True or not _u64(op) or op == 0):
            raise RustDOSProbeError("Unconfirmed native fast resume acknowledgement")
        status = session._wait_deterministic(op, deadline)
        return status, status, _receipt(session, initial, status, op, target)
    except BaseException as error:
        # Even a lost acknowledgement may already have advanced the guest.
        # Never issue another resume or leave uncertain pacing on the owner.
        session._close_after_error(error)
        raise
