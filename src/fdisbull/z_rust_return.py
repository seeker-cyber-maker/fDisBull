"""Validation of return evidence from normalized debugger snapshots."""

__all__ = ["return_evidence"]

_UINT32_MAX = (1 << 32) - 1
_VM_FLAG = 1 << 17
_SEGMENT_NAMES = ("cs", "ds", "es", "fs", "gs", "ss")


def _plain_dict(value, label):
    """Return value when it is exactly a dict, otherwise raise ValueError."""
    if type(value) is not dict:
        raise ValueError(f"{label} must be a plain dict")
    return value


def _field(snapshot, name, label):
    """Get a required field from a snapshot."""
    if name not in snapshot:
        raise ValueError(f"{label} is missing required field {name!r}")
    return snapshot[name]


def _int_value(value, label):
    """Validate an exact int, rejecting booleans and subclasses."""
    if type(value) is not int:
        raise ValueError(f"{label} must be an integer")
    return value


def _uint(value, bits, label):
    """Validate an unsigned integer of the requested bit width."""
    number = _int_value(value, label)
    if number < 0 or number > (1 << bits) - 1:
        raise ValueError(f"{label} must be an unsigned {bits}-bit integer")
    return number


def _nonnegative_int(value, label):
    """Validate a nonnegative exact int."""
    number = _int_value(value, label)
    if number < 0:
        raise ValueError(f"{label} must be a nonnegative integer")
    return number


def _validate_snapshot(snapshot, label):
    """Validate one snapshot and return the values needed for comparison."""
    snapshot = _plain_dict(snapshot, label)

    run = _field(snapshot, "run", label)
    if type(run) is not str or not run.strip():
        raise ValueError(f"{label}.run must be a nonblank string")

    cpu_mode = _field(snapshot, "cpu_mode", label)
    if type(cpu_mode) is not str or cpu_mode != "protected":
        raise ValueError(f"{label}.cpu_mode must be 'protected'")

    code_bits = _int_value(_field(snapshot, "code_bits", label), f"{label}.code_bits")
    if code_bits != 32:
        raise ValueError(f"{label}.code_bits must be 32")

    flags = _uint(_field(snapshot, "flags", label), 32, f"{label}.flags")
    if flags & _VM_FLAG:
        raise ValueError(f"{label}.flags must have the VM flag bit clear")

    ip = _uint(_field(snapshot, "ip", label), 32, f"{label}.ip")
    esp = _uint(_field(snapshot, "esp", label), 32, f"{label}.esp")

    segments = _field(snapshot, "segments", label)
    if type(segments) is not dict:
        raise ValueError(f"{label}.segments must be a plain dict")

    segment_values = []
    for name in _SEGMENT_NAMES:
        if name not in segments:
            raise ValueError(f"{label}.segments is missing required segment {name!r}")
        segment_values.append(
            _uint(segments[name], 16, f"{label}.segments.{name}")
        )

    icount = _nonnegative_int(
        _field(snapshot, "icount", label), f"{label}.icount"
    )
    state_seq = _nonnegative_int(
        _field(snapshot, "state_seq", label), f"{label}.state_seq"
    )

    return run, ip, esp, tuple(segment_values), icount, state_seq


def return_evidence(before, after, return_address):
    """Validate snapshots and return the requested return evidence."""
    (
        before_run,
        before_ip,
        before_esp,
        before_segments,
        before_icount,
        before_state_seq,
    ) = _validate_snapshot(before, "before")

    (
        after_run,
        after_ip,
        after_esp,
        after_segments,
        after_icount,
        after_state_seq,
    ) = _validate_snapshot(after, "after")

    if before_run != after_run:
        raise ValueError("run must match between before and after snapshots")

    if after_icount <= before_icount:
        raise ValueError("after.icount must strictly exceed before.icount")
    if after_state_seq <= before_state_seq:
        raise ValueError("after.state_seq must strictly exceed before.state_seq")

    if before_ip > _UINT32_MAX - 5:
        raise ValueError("before.ip cannot advance by five without wrapping")

    return_address = _uint(return_address, 32, "return_address")
    if return_address != before_ip + 5:
        raise ValueError("return_address must equal before.ip + 5 without wrap")

    return dict(
        return_address_matches=after_ip == return_address,
        returned_stack_matches=before_esp == after_esp,
        returned_segments_match=before_segments == after_segments,
        retired_instructions=after_icount - before_icount,
    )
