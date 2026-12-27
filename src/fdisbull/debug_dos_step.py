"""Bounded debugger steps on the owned, normal-core DOSBox-X transport."""

import time

import iced_x86 as ix

from .debug_semantics import normalize_stop
from .debug_errors import DebuggerError
from .execution_trace import _native_controls, _observe, _trace_idle
from .operation_budget import RpcAdmissionTimeout, deadline_scope, request_deadline, run_cleanup_scope


class _Unsupported(ValueError):
    """A later requested unit may leave a verified prefix at this stop."""


def _revision(d, reply, revision):
    if (reply.get("session_id") != d.session_id or type(reply.get("state_revision")) is not int
            or reply["state_revision"] != revision):
        raise DebuggerError("DOS step session or state revision changed")


_STOP_SETTLE_SECONDS = 0.25
_STOP_POLL_SECONDS = 0.01


def _settle_stop(d, revision, owner, *, accept_other_stop):
    """Observe only the current session. Only a confirmed racing stop can be returned."""
    rpc = getattr(d, "rpc", None)
    deadline = getattr(d, "_rpc_deadline", None)
    lock = getattr(rpc, "lock", None)
    locked = getattr(lock, "locked", None)
    if not owner or rpc is None or deadline is None:
        return None
    limit = min(time.monotonic() + _STOP_SETTLE_SECONDS, deadline - 1.0)
    if limit <= time.monotonic():
        return None
    # Bound the read itself as well as the poll loop. No new grace period.
    with deadline_scope(d, limit, rpc_ms=250, admission_ms=0, cleanup_ms=0):
        for _ in range(25):
            if (time.monotonic() >= limit or d.closed or d.rpc is not rpc
                    or getattr(d, "session_id", None) != owner
                    or getattr(rpc, "reader", None) is None
                    or getattr(rpc, "writer", None) is None
                    or (locked is not None and locked())):
                return None
            status = d.call("session.status")
            if not isinstance(status, dict) or status.get("session_id") != owner:
                return None
            state = status.get("state")
            if state in ("stopped", "exited"):
                _revision(d, status, revision + 1)
                if accept_other_stop:
                    stop = status.get("last_stop")
                    if (isinstance(stop, dict)
                            and isinstance(stop.get("kind"), str)
                            and stop["kind"].strip() not in ("", "pause")):
                        return status
                return None
            if state != "running":
                return None
            _revision(d, status, revision)
            time.sleep(min(_STOP_POLL_SECONDS, max(0, limit - time.monotonic())))
    return None


def _inventory(d, revision):
    controls, page = _native_controls(d)
    _revision(d, page, revision)
    points = {c["id"]: c for c in controls}
    registry = getattr(d, "_experiment_breakpoints", {})
    if (len(points) != len(page["breakpoints"]) or set(points) != set(registry)
            or any(c["once"] is not False or c["space"] != "segmented" for c in controls)):
        raise ValueError("DOS step requires known persistent execution controls")
    for key, point in points.items():
        spec = registry[key]
        address = d.project_address(dict(space="segmented", segment=hex(point["segment"]), offset=hex(point["offset"])))
        if spec.get("access") != "x" or address is None or int(address, 16) != int(spec["address"], 16):
            raise ValueError("DOS step execution point differs from the registered project site")
    return points


def _prepare(d, mode, previous):
    event, before = _observe(d, 0)
    status, regs = before["status"], before["registers"]
    revision = status["state_revision"]
    _revision(d, status, revision)
    _revision(d, regs, revision)
    if previous is not None and previous != status:
        raise DebuggerError("Stop changed between DOS steps")
    ip = int(regs["instruction_pointer"], 16)
    data = bytes.fromhex(event["execution_bytes"])
    ins = ix.Decoder(16, data, ip=ip).decode()
    index = int(event["project_address"], 16) - d.static_base if event["project_address"] else -1
    # The low-level step RPC does not dispatch DOSBox callbacks reliably.
    # Keep it on ordinary original instructions, never a callback, INT,
    # mode switch, REP group, far transfer or unqualified indirect call.
    branch = ins.flow_control in (ix.FlowControl.CONDITIONAL_BRANCH, ix.FlowControl.UNCONDITIONAL_BRANCH)
    near_call = ins.code == ix.Code.CALL_REL16 and data[0] == 0xe8
    # Admit mode 13h, current mode, keyboard status and mouse position/buttons.
    # Inspect the original unprefixed INT and live AX, never the vector alone.
    ax = int(regs["general"]["eax"], 16) & 0xffff
    interrupt = (mode == "over" and ins.code == ix.Code.INT_IMM8 and ins.len == 2
                 and ((ins.immediate8 == 0x10 and (ax == 0x13 or ax >> 8 == 0x0f))
                      or (ins.immediate8 == 0x16 and ax >> 8 == 1)
                      or (ins.immediate8 == 0x33 and ax == 3)))
    if (index < 0 or ins.is_invalid or ip + ins.len > 0xffff or regs.get("stack_bits") != 16
            or data[:ins.len] != d.expected[index:index + ins.len]
            or ins.is_privileged or ins.has_rep_prefix or ins.has_repne_prefix or ins.has_lock_prefix
            or int(regs["flags"], 16) & 0x100
            or ins.mnemonic in (ix.Mnemonic.POPF, ix.Mnemonic.POPFD, ix.Mnemonic.LSS)
            or (ins.op0_register == ix.Register.SS and ins.mnemonic in (ix.Mnemonic.MOV, ix.Mnemonic.POP))
            or not (ins.flow_control == ix.FlowControl.NEXT or near_call or interrupt or ins.code == ix.Code.RETNW
                    or branch and ins.op0_kind == ix.OpKind.NEAR_BRANCH16)
            or mode == "over" and (ins.is_loop or ins.is_loopcc)):
        raise _Unsupported("DOS step requires an ordinary mapped real-mode instruction")
    if near_call:
        sp = int(regs["general"]["esp"], 16) & 0xffff
        slot = int(regs["segments"]["ss"], 16) * 16 + sp - 2
        if (sp < 2 or not 0x500 <= slot <= 0x9fffe
                or not 0 <= index - ip + ins.near_branch16 < d.module_size):
            raise _Unsupported("DOS CALL needs an ordinary stack and mapped near target")
    points = _inventory(d, revision)
    if mode == "over" and (near_call or interrupt):
        if index + ins.len >= d.module_size:
            raise ValueError("DOS step-over needs a mapped return site")
        target = int(regs["segments"]["cs"], 16) * 16 + ins.next_ip16
        if interrupt:
            # FLAGS, CS and IP are three words. Keep the whole frame in
            # conventional RAM and clear of the INT and return instruction.
            sp = int(regs["general"]["esp"], 16) & 0xffff
            top = int(regs["segments"]["ss"], 16) * 16 + sp
            if (sp < 6 or top - 6 < 0x500 or top > 0xa0000
                    or (top - 6 < target + 15 and top > target - ins.len)):
                raise _Unsupported("DOS interrupt needs a safe real-mode stack frame")
        if any(p["segment"] * 16 + p["offset"] == target for p in points.values()):
            raise ValueError("DOS step-over return point conflicts with an existing execution point")
    elif points:
        raise ValueError("Remove execution points before a low-level DOS step")
    return regs, revision, ins, points


def _endpoint(d, reply, revision):
    status = d.call("session.status")
    _revision(d, reply, revision)
    _revision(d, status, revision)
    reason = reply.get("stop_reason")
    if (not isinstance(reason, dict) or not reason.get("kind") or status.get("last_stop") != reason
            or reply.get("state", status["state"]) != status["state"]):
        raise DebuggerError("DOS step stop reason changed")
    if status["state"] == "exited":
        if reason["kind"] not in ("guest_exit", "guest_tsr", "exited"):
            raise DebuggerError("Unqualified DOS process exit")
        return status, None
    if status["state"] != "stopped":
        raise DebuggerError("DOS step did not reach a stopped CPU")
    regs = d.registers()
    _revision(d, regs, revision)
    address = reason.get("address")
    if address and (address.get("space") != "segmented" or int(address["segment"], 16) != int(regs["cs"], 16)
                    or int(address["offset"], 16) != int(regs["ip"], 16)):
        raise DebuggerError("DOS step stop address differs from the stopped CPU")
    if d.call("session.status") != status:
        raise DebuggerError("DOS stop changed during readback")
    return status, regs


def _single(d, before, revision, ins):
    reply = d.call("execution.step", {"mode": "into"})
    with run_cleanup_scope(d):
        status, regs = _endpoint(d, reply, revision + 1)
        reason = status["last_stop"]
        if regs is None:
            return reason["kind"], status, None, None
        if _inventory(d, revision + 1):
            raise DebuggerError("Unexpected controls during DOS step")
        actual = {k: v for k, v in regs.items() if k not in ("cs", "ip", "project_address")}
        if reply.get("registers") != actual:
            raise DebuggerError("DOS step register readback mismatch")
        if reason["kind"] != "step":
            return "foreign_stop", status, regs, None
        ip = int(regs["ip"], 16)
        if (not reason.get("address") or regs["cpu_mode"] != "real" or regs["cs"] != before["segments"]["cs"]
                or ins.flow_control == ix.FlowControl.NEXT and ip != ins.next_ip16
                or (ins.flow_control in (ix.FlowControl.CALL, ix.FlowControl.UNCONDITIONAL_BRANCH)
                    and ip != ins.near_branch16)
                or (ins.flow_control == ix.FlowControl.CONDITIONAL_BRANCH
                    and ip not in (ins.next_ip16, ins.near_branch16))):
            return "unqualified_boundary", status, regs, None
        return "step", status, regs, None


def _wait(d, revision):
    owner, rpc = d.session_id, d.rpc
    try:
        op = d.call("execution.continue")
        _revision(d, op, revision)
        if not op.get("operation_id") or op.get("state") != "running":
            raise DebuggerError("DOS step-over did not confirm continuation")
    except RpcAdmissionTimeout:
        raise  # Nothing was sent.
    except Exception:
        # A return breakpoint can complete a concurrent session.stop with
        # state "stopped". Observe that race before closing the same channel.
        # Never replay the request or treat the missing reply as success.
        try:
            if d.rpc is rpc:
                with run_cleanup_scope(d):
                    _settle_stop(d, revision, owner, accept_other_stop=False)
        except Exception:
            pass  # Keep the original failure even if readback fails.
        raise
    while True:
        # Keep reply transport time separate from the native wait.
        left = int((d._rpc_deadline - time.monotonic()) * 1000)
        if left <= 15:
            break
        try:
            reply = d.call("execution.wait", {"operation_id": op["operation_id"], "timeout_ms": min(50, left - 15)})
        except RpcAdmissionTimeout:
            break
        if reply.get("running") is not True:
            return reply, False
        _revision(d, reply, revision)
    with run_cleanup_scope(d):
        status = d.call("session.status")
        if status.get("state") == "running":
            _revision(d, status, revision)
            owner = d.session_id
            try:
                pause = d.call("execution.pause")
            except RpcAdmissionTimeout:
                raise  # Refused before dispatch.
            except Exception as error:
                # A stop can win between status and the pause request. A lost
                # reply may also leave a pause pending before the final stop.
                try:
                    terminal = _settle_stop(
                        d, revision, owner, accept_other_stop=isinstance(error, DebuggerError))
                    if terminal is not None:
                        return dict(terminal, stop_reason=terminal["last_stop"]), True
                except Exception:
                    # An unverified readback cannot replace the pause failure.
                    pass
                raise
            _revision(d, pause, revision)
            if not pause.get("operation_id"):
                raise DebuggerError("DOS step-over pause identity missing")
            return d.call("execution.wait", {"operation_id": pause["operation_id"], "timeout_ms": 1000}), True
        # A real stop raced the deadline. Preserve that terminal result.
        return dict(status, stop_reason=status.get("last_stop")), False


def _over(d, before, revision, ins, points):
    # Native execution.step(over) blocks on non-returning calls and leaves
    # an invisible breakpoint if an operator point interrupts the callee.
    # Use a named point, normal callback dispatch, and explicit release.
    cs = before["segments"]["cs"]
    address = dict(space="segmented", segment=cs, offset=f"0x{ins.next_ip16:08X}")
    spec = dict(kind="execution", address=address, once=False)
    armed = d.call("breakpoints.create", spec)
    _revision(d, armed, revision + 1)
    key = armed.get("breakpoint_id")
    if not key or key in points or any(armed.get(k) != v for k, v in spec.items()):
        raise DebuggerError("DOS step-over failed to identify its return point")
    d._remember_breakpoints(dict(access="x", address=d.project_address(address)), armed)
    target = dict(id=key, space="segmented", segment=int(cs, 16), offset=ins.next_ip16, once=False)
    expected = {**points, key: target}
    if _inventory(d, revision + 1) != expected:
        raise DebuggerError("DOS step-over controls changed before dispatch")
    reply, pause_requested = _wait(d, revision + 1)
    with run_cleanup_scope(d):
        status, regs = _endpoint(d, reply, revision + 2)
        reason = status["last_stop"]
        armed.update(cleanup_pause_requested=pause_requested,
                     cleanup_pause_confirmed=pause_requested and reason["kind"] == "pause")
        if regs is None:
            # DOSBox-X refuses breakpoint deletion after guest termination.
            d.close()
            return reason["kind"], status, None, dict(armed, released_by="session_close")
        if _inventory(d, revision + 2) != expected:
            raise DebuggerError("DOS step-over controls changed before release")
        deleted = d.delete_breakpoint(key)
        _revision(d, deleted, revision + 3)
        if (deleted.get("deleted") is not True or deleted.get("breakpoint_id") != key
                or _inventory(d, revision + 3) != points):
            raise DebuggerError("DOS step-over could not verify return point removal")
        current = d.call("session.status")
        after = d.registers()
        if current != dict(status, state_revision=revision + 3) or after != dict(regs, state_revision=revision + 3):
            raise DebuggerError("DOS step-over CPU changed during return point removal")
        outcome = "foreign_stop"
        if armed["cleanup_pause_confirmed"]:
            outcome = "timeout"
        elif reason["kind"] == "breakpoint" and reason.get("breakpoint_id") in points:
            hit = points[reason["breakpoint_id"]]
            if (reason.get("address") and hit["segment"] == int(regs["cs"], 16)
                    and hit["offset"] == int(regs["ip"], 16)):
                outcome = "breakpoint"
        elif reason["kind"] == "breakpoint" and reason.get("breakpoint_id") == key:
            matched = (reason.get("address") == address and regs["cpu_mode"] == "real"
                       and regs["address_context"] == before["address_context"]
                       and regs["segments"]["ss"] == before["segments"]["ss"]
                       and regs["general"]["esp"] == before["general"]["esp"])
            outcome = "step" if matched else "unqualified_return"
        return outcome, current, after, dict(armed, released_by="breakpoints.delete")


def dos_step(d, count, timeout_ms, mode):
    if d.closed or d.metadata.get("backend", "dosbox") != "dosbox":
        raise ValueError("Step requires native DOSBox-X")
    from .dosbox_rpc import DOSBoxRPC
    if not isinstance(d.rpc, DOSBoxRPC):
        raise ValueError("Step requires native DOSBox-X")
    if (type(count) is not int or not 1 <= count <= 10000 or mode not in ("into", "over")
            or mode == "over" and count != 1):
        raise ValueError("DOS step needs 1..10000 into steps or one over step")
    deadline = request_deadline(d, timeout_ms)
    if getattr(d, "_hooks", None) or getattr(d, "_layers", None):
        raise ValueError("DOS step requires no hooks or active layers")
    steps = 0
    status = regs = point = None
    with deadline_scope(d, deadline, rpc_ms=15000, admission_ms=5, cleanup_ms=3000):
        try:
            _trace_idle(d)
            for _ in range(count):
                before, revision, ins, points = _prepare(d, mode, status)
                if deadline - time.monotonic() < 0.015:
                    raise RpcAdmissionTimeout("No time to dispatch DOS step")
                try:
                    if mode == "over" and ins.code in (ix.Code.CALL_REL16, ix.Code.INT_IMM8):
                        outcome, status, regs, point = _over(d, before, revision, ins, points)
                    else:
                        outcome, status, regs, point = _single(d, before, revision, ins)
                except BaseException:
                    # A lost reply can leave an armed point or a running guest.
                    # No replay, speculative deletion or unconfirmed resumption.
                    if not d.closed:
                        try:
                            # Use the same fixed cleanup deadline as pause
                            # readback, even when step admission has expired.
                            with run_cleanup_scope(d):
                                d.close()
                        except Exception:
                            # Match DebugSession.__exit__. The close receipt
                            # records cleanup without hiding the failed step.
                            pass
                    raise
                if outcome != "step":
                    break
                steps += 1
        except _Unsupported:
            if not steps:
                raise
            outcome = "unqualified_boundary"
        except RpcAdmissionTimeout:
            if d.closed:
                raise
            outcome = "timeout"
            with run_cleanup_scope(d):
                status = d.call("session.status")
                if status.get("state") != "stopped":
                    raise ValueError("DOS step requires a stopped CPU")
                regs = d.registers()
                _revision(d, regs, status["state_revision"])
                _revision(d, status, regs["state_revision"])
    reason = status["last_stop"]
    result = dict(run=d.run_id, backend="dosbox", mode=mode, steps=steps, requested_steps=count,
                  completed=steps == count, timed_out=outcome == "timeout", state=status["state"],
                  outcome=outcome, reason=outcome, registers=regs, status=status, stop_reason=reason,
                  budget_unit="verified debugger steps", timeout_ms=timeout_ms,
                  stop=normalize_stop("dosbox", reason, outcome=outcome), hook_hits=[])
    if point:
        result["return_point"] = point
        if ins.code == ix.Code.INT_IMM8:
            result["interrupt"] = dict(vector=ins.immediate8, ax=int(before["general"]["eax"], 16) & 0xffff)
            result["evidence"] = "Checks CS:IP and SS:ESP at the owned continuation if reached. IRET execution is unobserved."
        else:
            result["evidence"] = "Checks CS:IP and SS:ESP at the owned continuation if reached. RET execution is unobserved."
    if outcome == "breakpoint":
        result["breakpoint_id"] = reason["breakpoint_id"]
    d._event("step", result)
    return result
