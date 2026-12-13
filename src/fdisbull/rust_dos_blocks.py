"""Group only predicted, fully verified register instructions before a data stop.

This path never searches a trace retrospectively for a memory hit. Stop the
plan *before* the first possible data operand, any change of execution mode,
an unmodeled instruction, or the caller's next execution point. All observed
fetches and their registers must then match in order. No speculative replay.
"""
import time

import iced_x86 as ix

from .rust_dos_access import _near_transfer, _segment
from .rust_dos_boundary import UnqualifiedBoundary, _registers, advance
from .rust_dos_scalar import scalar_result
from .rust_dos_trace import _native_hex


_PLAIN = frozenset(getattr(ix.Mnemonic, op) for op in (
    "NOP", "MOV", "MOVZX", "MOVSX", "XCHG", "CBW", "CWD", "CWDE", "CDQ",
    "INC", "DEC", "ADD", "SUB", "ADC", "SBB", "CMP", "NEG", "NOT",
))
_BRANCHES = (ix.FlowControl.CONDITIONAL_BRANCH, ix.FlowControl.UNCONDITIONAL_BRANCH)


def _next_registers(ins, data, regs, factory):
    if (ins.is_invalid or ins.has_lock_prefix or ins.has_rep_prefix or ins.has_repne_prefix
            or ins.has_segment_prefix or regs["eip"] + ins.len > 0xffff
            or factory.info(ins).used_memory()):
        return None
    try:
        if ins.flow_control in _BRANCHES:
            return _near_transfer(ins, data, regs)
        if ins.flow_control != ix.FlowControl.NEXT or ins.mnemonic not in _PLAIN:
            return None
        # Exclude MOV of segment, control, debug and other non-GPR state.
        if any(ins.op_kind(i) == ix.OpKind.REGISTER and not ix.RegisterExt.is_gpr(ins.op_register(i))
               for i in range(ins.op_count)):
            return None
        expected, write, undefined = scalar_result(ins, regs)
        return expected if write is None and not undefined else None
    except UnqualifiedBoundary:
        return None  # The ordinary single-step planner owns the next decision.


def _plan(regs, original, observed, start, targets, limit, valid_range):
    """Return the prefix inside a small, unchanged CS-relative code window."""
    checks = []
    factory = ix.InstructionInfoFactory()
    for _ in range(limit):
        ip = regs["eip"]
        pos = ip - start
        if not 0 <= pos < len(original):
            break
        ins = ix.Decoder(16, original[pos:pos + 15], ip=ip).decode()
        data = original[pos:pos + ins.len]
        if len(data) != ins.len or observed[pos:pos + ins.len] != data:
            break
        expected = _next_registers(ins, data, regs, factory)
        if expected is None or expected["eip"] not in valid_range:
            break
        checks.append((regs, data.hex()))
        regs = expected
        if regs["cs"] * 16 + regs["eip"] in targets:
            break
    return checks, regs


def _endpoint(session, before, step, expected):
    if step.get("reason") != "step" or _registers(step["registers"]) != expected:
        raise UnqualifiedBoundary("Register block stopped early or at unexpected registers")
    actual = session.probe.registers()
    status = session._raw_status()
    mode = before["cpu_mode"]
    pc = f'{expected["cs"]:04X}:{expected["eip"]:04X}'
    trace = status.get("trace") or {}
    if (status.get("paused") is not True or status.get("quiescent") is not True
            or status.get("program") != before["program"] or status.get("cs_ip") != pc
            or step.get("cs_ip") != pc or (status.get("stop") or {}).get("reason") != "step"
            or status.get("breakpoints") != 0 or status.get("watchpoints") != 0
            or trace.get("active") is not False or trace.get("enabled") is not False
            or type(trace.get("total_recorded")) is not int
            or trace["total_recorded"] != step["register_block_trace_next"]
            or _native_hex(actual, "ip", 4) != expected["eip"]
            or _native_hex(step["registers"], "ip", 4) != expected["eip"]
            or status.get("icount") != step["icount"] or status.get("cpu_mode") != mode
            or _registers(actual) != expected or actual["system"].get("mode") != mode
            or actual["system"].get("code32") is not False
            or _native_hex(actual, "cr0", 8) & 0x80000001 != int(mode == "v86")
            or any(type(step.get(k)) is not int or status.get(k) != step[k] or actual.get(k) != step[k]
                   for k in ("state_seq", "stop_seq"))):
        raise UnqualifiedBoundary("Register block lost its paused CPU endpoint")
    _segment(actual, "cs", expected["cs"])
    return status


def try_register_block(session, before, remaining, deadline):
    """Advance a verified prefix, falling back only before a native step is requested."""
    regs = before["registers"]
    ip = regs["eip"]
    code = bytes.fromhex(before["execution_bytes"])
    if _next_registers(ix.Decoder(16, code, ip=ip).decode(), code, regs,
                       ix.InstructionInfoFactory()) is None:
        return None
    base = session.runtime_base - regs["cs"] * 16
    legal = range(max(0, base), min(0x10000, base + session.module_size))
    if ip not in legal:
        return None
    start = max(legal.start, ip - 64)
    end = min(legal.stop, ip + 256)
    original = session._expected_image()[start - base:end - base]
    address = dict(space="segmented", segment=regs["cs"], offset=start)
    observed = bytes.fromhex(session.memory(address, length=end-start)["hex"])
    targets = {v["linear"] for v in session._access_points.values() if v["access"] == "x"}
    checks, expected = _plan(regs, original, observed, start, targets, min(remaining, 128), legal)
    if len(checks) < 2:
        return None
    timeout = int((deadline - time.monotonic()) * 1000)
    if timeout < 1:
        raise TimeoutError("Instruction access deadline expired before register block")
    step = advance(session, before, timeout_ms=timeout, register_block=checks)
    try:
        return _endpoint(session, before, step, expected), len(checks)
    except BaseException as exc:
        # Several guest instructions may have run. Never resubmit a prefix
        # or report that it contained no accesses after losing its evidence.
        if not session.closed:
            session._close_after_error(exc)
        raise
