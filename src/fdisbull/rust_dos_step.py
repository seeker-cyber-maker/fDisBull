"""One stock step_over request, with independent start, fetch and stop evidence."""

import time

import iced_x86 as ix

from .memory_search_runtime import _locked
from .rust_dos_acceleration import _input_complete
from .rust_dos_access import _near_transfer
from .rust_dos_boundary import UnqualifiedBoundary, _registers, observe
from .rust_dos_probe import RustDOSEditConflict, RustDOSProbeError
from .rust_dos_segments import _check_cache
from .rust_dos_strings import string_form
from .rust_dos_trace import _native_hex
from .rust_dos_transfer import _identity, _u64


_LOOPS = (ix.Mnemonic.LOOP, ix.Mnemonic.LOOPE, ix.Mnemonic.LOOPNE)


def verify_into(start, count, reply, status):
    """Compare a counted step with the independently sampled native stop."""
    stop = status.get("stop") or {}
    if (not _u64(start) or not _u64(reply.get("icount")) or not _u64(status.get("icount"))
            or status["icount"] != start + count or status.get("paused") is not True
            or _identity(reply) != _identity(status) or stop.get("reason") != "step"
            or stop.get("seq") != status["stop_seq"] or not _u64(reply.get("op"))
            or stop.get("op") != reply["op"] or stop.get("registers") != reply.get("registers")
            or any(stop.get(k) != reply.get(k) or status.get(k) != reply.get(k) for k in ("icount", "cs_ip"))):
        raise RustDOSProbeError("Counted step disagrees with the stopped CPU")


def _admit(session):
    session._require_native_execution()
    session._check_checkpoint_guards()
    for name in ("_rewind_history", "_cpu_delta_history", "_frame_timeline"):
        history = getattr(session, name, None) or {}
        if history.get("valid") or history.get("frozen") or history.get("mixed_frozen"):
            raise ValueError("Step over cannot run during active or frozen history")
    if any(getattr(session, key, None) for key in (
            "_hooks", "_layers", "_overlay", "_keyboard_leases", "_mouse_leases",
            "_frame_pending_ops", "_frame_input_ops")):
        raise ValueError("Step over requires no layers, hooks or held inputs")
    controls = session._native_control_ids()
    before = observe(session)
    raw = session.probe.registers()
    status = session._raw_status()
    trace = status.get("trace") or {}
    regs = before["registers"]
    if (status.get("paused") is not True or status.get("quiescent") is not True
            or status.get("input_queue") != 0 or not _input_complete(session)
            or status.get("watchpoints") != len(session._watch_inventory())
            or status.get("breakpoints") != sum(not k.startswith("wp:") for k in controls)
            or trace.get("active") is not False or trace.get("enabled") is not False
            or not _u64(trace.get("total_recorded")) or not _u64(before["icount"])
            or _identity(status) != _identity(before) or _identity(raw) != _identity(before)
            or any(status.get(k) != before[k] for k in ("program", "icount", "cpu_mode"))
            or raw["system"]["mode"] != before["cpu_mode"] or raw["system"]["code32"] is not False
            or _native_hex(raw, "cr0", 8) & 0x80000001 != int(before["cpu_mode"] == "v86")
            or _registers(raw) != regs):
        raise ValueError("Step over requires a stable quiescent paused boundary")
    for name in ("cs", "ss"):
        _check_cache(raw, name, regs[name])
    data = bytes.fromhex(before["execution_bytes"])
    ins = ix.Decoder(16, data, ip=regs["eip"]).decode()
    if regs["eip"] + ins.len > 0xffff:
        raise ValueError("Step over would wrap the instruction pointer")
    form = string_form(data) if ins.is_string_instruction else None
    if ins.is_string_instruction and (ins.has_rep_prefix or ins.has_repne_prefix) and not form:
        raise ValueError("Unsupported repeated string encoding for step over")
    if ins.mnemonic in _LOOPS and ins.len != 2:
        raise ValueError("Step over requires unprefixed LOOP")
    return before, ins, form, controls, trace["total_recorded"]


def _endpoint(session, reply, before, controls, total):
    """Check the operation, journal stop and live CPU against the one-fetch recording."""
    probe = session.probe
    if (reply.get("paused") is not True or not _u64(reply.get("op")) or not reply["op"]
            or not _u64(reply.get("seq")) or reply["seq"] <= before["state_seq"]
            or reply.get("req") != reply["op"] or not _u64(reply.get("icount"))
            or reply["icount"] <= before["icount"]):
        raise RustDOSProbeError("Step over lacks a stopped operation or counter advance")
    op = probe._json_request("GET", f'/api/ops/{reply["op"]}', timeout=5)
    page = probe.trace_query(last_n=1)
    actual = probe.registers()
    inventory = session._native_control_ids()
    status = session._raw_status()
    stop = status.get("stop") or {}
    trace = status.get("trace") or {}
    if (op.get("kind") != "step_over" or op.get("state") != "stopped"
            or op.get("error") is not None or op.get("superseded_by") is not None
            or op.get("op") != reply["op"] or op.get("start_seq") != reply.get("seq")
            or op.get("end_seq") != status.get("stop_seq")
            or op.get("end") != stop or op.get("stop") != stop
            or stop.get("cause") != reply["op"] or stop.get("op") != reply["op"]
            or stop.get("seq") != status["stop_seq"] or stop.get("type") != "paused"
            or any(stop.get(k) != reply.get(k) for k in (
                "cs_ip", "registers", "icount", "reason", "target", "breakpoint", "watch", "exit"))
            or _identity(status) != _identity(reply) or _identity(actual) != _identity(status)
            or status["state_seq"] != status["stop_seq"] or status["stop_seq"] <= reply["seq"]
            or status["stop_seq"] <= before["stop_seq"] or not _u64(status.get("icount"))
            or status.get("watchpoints") != len(session._watch_inventory())
            or status.get("breakpoints") != sum(not k.startswith("wp:") for k in controls)
            or status.get("paused") is not True or status.get("quiescent") is not True
            or any(status.get(k) != reply[k] for k in ("icount", "cs_ip")) or controls != inventory):
        raise RustDOSProbeError("Step over operation and stopped state disagree")
    if reply.get("breakpoint") is not None:
        if reply["reason"] != "breakpoint" or reply["breakpoint"] not in controls:
            raise RustDOSProbeError("Step over breakpoint is not an owned execution point")
        if status.get("cpu_mode") == "protected":
            # A callee can change modes before hitting an existing point.
            # Its native breakpoint ID and operation are observed above.
            # CS now names a selector. No DOS projection or return claim.
            from .rust_dos_trace import _protected_snapshot
            boundary = _protected_snapshot(status, actual)
            linear = int(boundary["cs"]["base"], 16) + boundary["registers"]["eip"]
            if (not int(boundary["cr0"], 16) & 0x80000000 and linear < 0x100000
                    and linear != int(reply["breakpoint"], 16)):
                raise RustDOSProbeError("Step over breakpoint differs from the protected code address")
        elif session._runtime_linear(reply["cs_ip"]) != int(reply["breakpoint"], 16):
            raise RustDOSProbeError("Step over breakpoint differs from the stopped DOS address")
    if reply["reason"] == "watchpoint":
        watch = reply.get("watch") or {}
        if not watch.get("len") or session._watch_inventory().get(watch.get("addr")) != watch["len"]:
            raise RustDOSProbeError("Step over watchpoint is not an owned data point")
    rows = page.get("entries")
    if (trace.get("enabled") is not False or trace.get("active") is not False
            or trace.get("total_recorded") != total + 1 or page.get("next") != total + 1
            or _identity(page) != _identity(status) or page.get("truncated") is not False
            or not _u64(page.get("dropped")) or page["dropped"] != 0
            or not _u64(page.get("count")) or page["count"] != 1 or not isinstance(rows, list)
            or len(rows) != 1 or not isinstance(rows[0], dict) or not _u64(rows[0].get("icount"))
            or rows[0]["icount"] != before["icount"]
            or rows[0].get("code32") is not False or _registers(rows[0]) != before["registers"]
            or _native_hex(rows[0], "ip", 4) != before["registers"]["eip"]
            or bytes.fromhex(rows[0]["bytes"]).hex() != before["execution_bytes"]):
        raise RustDOSProbeError("Step over did not confirm the expected initial fetch")
    regs = _registers(actual)
    if (regs != _registers(reply["registers"])
            or any(actual.get(k) != v for k, v in reply["registers"].items())
            or _native_hex(actual, "ip", 4) != regs["eip"] & 0xffff
            or status["cpu_mode"] != actual["system"]["mode"]
            or status["cs_ip"] != f'{regs["cs"]:04X}:{regs["eip"]:0{8 if regs["eip"] > 65535 else 4}X}'):
        raise RustDOSProbeError("Step over CPU readback mismatch")
    return status, regs


def _completed(before, status, regs, ins, form):
    """Qualify a requested unit, not retirement or execution of a particular RET."""
    old = before["registers"]
    stop = status["stop"]
    if stop["reason"] == "program_exit":
        return False
    raw = stop["registers"]
    if (status["program"] != before["program"] or status["cpu_mode"] != before["cpu_mode"]
            or raw["system"].get("code32") is not False
            or _native_hex(raw, "cr0", 8) & 0x80000001 != int(before["cpu_mode"] == "v86")
            or bool(regs["eflags"] & 0x20000) != (before["cpu_mode"] == "v86")):
        return False
    _check_cache(raw, "cs", regs["cs"])
    fallthrough = regs["cs"] == old["cs"] and regs["eip"] == ins.next_ip16
    delta = status["icount"] - before["icount"]
    call = ins.mnemonic == ix.Mnemonic.CALL
    interrupt = ins.mnemonic in (ix.Mnemonic.INT, ix.Mnemonic.INT3, ix.Mnemonic.INTO)
    repeat = form and form[2]
    if not (call or interrupt or ins.mnemonic in _LOOPS or repeat):
        if delta != 1 or stop["reason"] != "step" or "target" in stop:
            return False
        if ins.flow_control in (ix.FlowControl.CONDITIONAL_BRANCH, ix.FlowControl.UNCONDITIONAL_BRANCH):
            try:
                return regs == _near_transfer(ins, bytes.fromhex(before["execution_bytes"]), old)
            except UnqualifiedBoundary:
                return False
        return ins.flow_control != ix.FlowControl.NEXT or fallthrough
    target = f'{old["cs"] * 16 + ins.next_ip16:05X}'
    if not fallthrough or stop["reason"] != "breakpoint" or stop.get("target") != target:
        return False
    if call or interrupt:
        _check_cache(raw, "ss", regs["ss"])
        # CALL $+3 can hit the target immediately with a live return slot.
        return ((not call or delta >= 2) and old["ss"] == regs["ss"] and old["esp"] == regs["esp"])
    cx = regs["ecx"] & 0xffff
    equal = bool(regs["eflags"] & 0x40)
    if ins.mnemonic in _LOOPS:
        return not cx or (ins.mnemonic != ix.Mnemonic.LOOP and equal != (ins.mnemonic == ix.Mnemonic.LOOPE))
    name, width, prefix = form
    visits = (old["ecx"] & 0xffff) - cx
    if (regs["ecx"] >> 16 != old["ecx"] >> 16 or visits < 0
            or cx and (not visits or not name.startswith(("CMPS", "SCAS")) or equal == (prefix == 0xf3))):
        return False
    displacement = visits * width * (-1 if old["eflags"] & 0x400 else 1)
    for key, excluded in (("esi", ("STOS", "SCAS")), ("edi", ("LODS",))):
        change = 0 if name.startswith(excluded) else displacement
        if regs[key] != (old[key] & 0xffff0000) | ((old[key] + change) & 0xffff):
            return False
    return True


@_locked
def step_over(session, deadline):
    probe = session.probe
    if probe._request_deadline is not None:
        deadline = min(deadline, probe._request_deadline)
    with probe.request_budget(deadline):
        before, ins, form, controls, total = _admit(session)
        seq = before["state_seq"]
        dispatched = False
        armed = False
        try:
            arm = probe._json_request("POST", "/api/trace", {"count": 1, "clear": False},
                                      if_state_seq=seq, timeout=5)
            armed = True
            if (arm.get("remaining") != 1 or arm.get("total_recorded") != total
                    or arm.get("active") is not True or arm.get("enabled") is not True
                    or _identity(arm) != _identity(before)):
                raise RustDOSProbeError("Step over trace arm mismatch")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Step over deadline expired before dispatch")
            try:
                dispatched = True
                reply = probe.step_over(timeout=remaining, if_state_seq=seq)
            except RustDOSEditConflict:
                # A rejected If-State-Seq cannot be retried. Preserve a
                # confirmed unchanged pause after disarming our recorder.
                dispatched = False
                raise
            status, regs = _endpoint(session, reply, before, controls, total)
            completed = _completed(before, status, regs, ins, form)
            reason = reply["reason"]
            if reason == "program_exit":
                outcome = session._stop_outcome(status, reason)
            elif reply.get("breakpoint") or reason == "watchpoint":
                outcome = reason
            else:
                outcome = "step" if completed else "step_mismatch"
            result = dict(reply, run=session.run_id, backend=session.backend_name, state="paused",
                          status=status, mode="over", outcome=outcome, requested_steps=1,
                          steps=int(completed), completed=completed, native_fetch=True,
                          icount_delta=reply["icount"] - before["icount"], icount_before=before["icount"],
                          counter_unit="native icount", steps_unit="requested step-over",
                          cpu_mode_before=before["cpu_mode"],
                          execution_bytes=before["execution_bytes"], started_at=before["address"],
                          fallthrough_ip=ins.next_ip16)
            session._describe_run_stop(result)
            session._execution_event("step", result)
            return result
        except BaseException as error:
            # A timed-out step_over may still be executing. Never replay it.
            if not armed and isinstance(error, RustDOSEditConflict):
                raise
            if dispatched:
                if not session.closed:
                    session._close_after_error(error)
            else:
                try:
                    with probe.request_budget(None):
                        stopped = probe.trace_stop(timeout=2)
                    if (stopped.get("active") is not False or stopped.get("enabled") is not False
                            or stopped.get("total_recorded") != total or _identity(stopped) != _identity(before)):
                        raise RustDOSProbeError("Step over trace cancellation mismatch")
                except BaseException as cleanup:
                    error.add_note(str(cleanup))
                    session._close_after_error(error)
            raise
