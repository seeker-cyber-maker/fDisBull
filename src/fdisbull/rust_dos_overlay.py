"""Bounded adapter-side register substitutions for execute-only layers.

The stock debugger has no fetch overlay. A substituted instruction is never
represented as an emulator fetch, counted as a native step, or written to RAM.
Ordinary instructions use a checked one-fetch native step.
"""
import time

from iced_x86 import Decoder, Mnemonic, OpKind

from .memory_search_runtime import _locked
from .operation_budget import request_deadline
from .rust_dos_access import _ALU, _IMMEDIATES, _alu_result, _carry_flags, _field, _near_transfer
from .rust_dos_boundary import UnqualifiedBoundary, _registers, advance, observe
from .rust_dos_probe import RustDOSProbeError


class LayerConflict(ValueError):
    """A live byte beneath an execute layer changed."""


def _plan_substitution(data, registers):
    """One complete DOS instruction, returning CPU edits and the undefined flags mask."""
    ip = registers["eip"]
    ins = Decoder(16, data, ip=ip).decode()
    if ins.is_invalid or ins.len != len(data) or ip + len(data) > 0x10000:
        raise UnqualifiedBoundary("Execute substitution needs one complete instruction")
    changes = {"eip": ins.next_ip16}
    if data == b"\x90":
        return changes, 0
    flags = _carry_flags(data, registers["eflags"]) if ins.mnemonic in (Mnemonic.CLC, Mnemonic.STC, Mnemonic.CMC) else None
    if flags is not None:
        return dict(changes, eflags=flags), 0
    if data[0] == 0xea:
        return dict(eip=ins.far_branch16, cs=ins.far_branch_selector), 0
    if ins.op0_kind == OpKind.NEAR_BRANCH16:
        expected = _near_transfer(ins, data, registers)
        changes["eip"] = expected["eip"]
        if expected.get("ecx") != registers.get("ecx"):
            changes["ecx"] = expected["ecx"]
        return changes, 0

    # Allow only an optional operand-size prefix. Exclude segment, address,
    # repeat, lock and redundant prefixes even if the decoder accepts them.
    opcode = data[1] if data[0] == 0x66 else data[0]
    op = ins.mnemonic
    unary = op in (Mnemonic.INC, Mnemonic.DEC)
    if (opcode in (0x26, 0x2e, 0x36, 0x3e, 0x64, 0x65, 0x66, 0x67, 0xf0, 0xf2, 0xf3)
            or op not in _ALU and op != Mnemonic.MOV and not unary
            or ins.op_count != (1 if unary else 2) or ins.op0_kind != OpKind.REGISTER):
        raise UnqualifiedBoundary("Unsupported execute substitution instruction or destination")
    name, shift, width = _field(ins.op0_register)
    if width not in (1, 2, 4) or (data[0] == 0x66) != (width == 4):
        raise UnqualifiedBoundary("Unsupported execute substitution width")
    sign = 1 << (width * 8 - 1)
    mask = 2 * sign - 1
    if unary:
        source = 1
    elif ins.op1_kind == OpKind.REGISTER:
        other, offset, size = _field(ins.op1_register)
        if size != width:
            raise UnqualifiedBoundary("Execute substitution register widths differ")
        source = (registers[other] >> offset) & mask
    elif ins.op1_kind in _IMMEDIATES:
        source = ins.immediate(1) & mask
    else:
        raise UnqualifiedBoundary("Execute substitution requires a register or immediate source")

    value, undefined = source, 0
    if op != Mnemonic.MOV:
        operation = ("ADD" if op == Mnemonic.INC else "SUB") if unary else _ALU[op]
        initial = registers["eflags"]
        dest = (registers[name] >> shift) & mask
        # Logical instructions leave AF undefined. Preserve its previous value
        # in this model and disclose that bit in the substitution receipt.
        value, flags, undefined = _alu_result(operation, dest, source, sign, initial, initial)
        changes["eflags"] = (flags & ~1) | (initial & 1) if unary else flags
    if op not in (Mnemonic.CMP, Mnemonic.TEST):
        changes[name] = (registers[name] & ~(mask << shift)) | (value << shift)
    return changes, undefined


def _substitution(data, registers):
    return _plan_substitution(data, registers)[0]


class RustDOSOverlayMixin:
    def _overlay_view(self, runtime, data, *, ip=None):
        overlay = getattr(self, "_overlay", {})
        if not overlay:
            return data
        result = bytes(overlay[runtime+i][1] if runtime+i in overlay else b for i, b in enumerate(data))
        extent = len(data) if ip is None else Decoder(16, result, ip=ip).decode().len
        for i, byte in enumerate(data[:extent]):
            patch = overlay.get(runtime+i)
            if patch and patch[0] != byte:
                raise LayerConflict(f"Execute layer conflicts with live RAM at {runtime+i:#x}")
        return result

    def _require_direct_fetch(self):
        if getattr(self, "_overlay", None):
            raise ValueError("Execute substitutions require a bounded run or step, native fetches unavailable")

    def _apply_substitution(self, before):
        regs = before["registers"]
        changes, undefined = _plan_substitution(bytes.fromhex(before["execution_bytes"]), regs)
        target = changes.get("cs", regs["cs"]) * 16 + changes["eip"]
        if not self.runtime_base <= target < self.runtime_base + self.module_size:
            raise UnqualifiedBoundary("Execute substitution would leave the mapped DOS image")
        try:
            self._checked_cpu_write(before["state_seq"], changes)
            raw = self.probe.registers()
            status = self._raw_status()
            if (status.get("paused") is not True or status["icount"] != before["icount"]
                    or status["state_seq"] != raw.get("state_seq") or status["program"] != before["program"]
                    or _registers(raw) != {**regs, **changes}):
                raise RustDOSProbeError("Execute substitution changed unrelated CPU state")
        except BaseException as error:
            self._close_after_error(error)
            raise
        return status, dict(project_address=before["project_address"], ram_bytes=before["ram_bytes"],
                            execution_bytes=before["execution_bytes"], changes=changes,
                            undefined_eflags_mask=undefined,
                            native_fetch=False, guest_ram_bytes_written=0, generation=self._layer_generation)

    @_locked
    def _run_overlay(self, *, guest_ms, timeout_ms, fast_forward, count=None):
        start = time.monotonic()
        deadline = request_deadline(self, timeout_ms)
        controls = self._native_control_ids()
        points = {self._runtime_linear(k): k for k in controls if not k.startswith("wp:")}
        status = self._raw_status()
        initial = self._guest_ns(status)
        substitutions = []
        limit = 128 if count is None else min(count, 128)
        outcome, reason = "instruction_budget", None
        steps = 0
        while steps < limit:
            remaining = int((deadline - time.monotonic()) * 1000)
            if remaining < 1:
                outcome = "timeout"
                break
            try:
                before = observe(self, layered=True)
            except LayerConflict as error:
                outcome, reason = "layer_conflict", dict(kind="layer_conflict", error=str(error))
                break
            if before["state_seq"] != status["state_seq"] or before["stop_seq"] != status["stop_seq"]:
                raise UnqualifiedBoundary("Stopped guest changed during execute substitution")
            if before["execution_bytes"] != before["ram_bytes"]:
                status, change = self._apply_substitution(before)
                substitutions.append(change)
                steps += 1
                pc = self._runtime_linear(status["cs_ip"])
                if pc in points:
                    outcome = "breakpoint"
                    reason = dict(kind=outcome, breakpoint_id=points[pc], dispatch="paused_rpc")
                    break
            else:
                step = advance(self, before, timeout_ms=remaining, verify_stops=True)
                status = self._raw_status()
                if not status["paused"] or step["stop_seq"] != status["stop_seq"]:
                    raise UnqualifiedBoundary("Native overlay step lost stop identity")
                steps += int(step["icount"] == before["icount"] + 1)
                if step.get("reason") != "step":
                    outcome = self._stop_outcome(status, "pause")
                    break
            if guest_ms is not None and self._guest_ns(status) - initial >= guest_ms * 1_000_000:
                outcome = "guest_time"
                break
        else:
            if count == steps:
                outcome = "step"
        result = dict(run=self.run_id, backend=self.backend_name, state="paused", paused=True,
                      outcome=outcome, status=status, timed_out=outcome == "timeout", hook_hits=[],
                      stop_reason=reason, steps=steps, native_steps=steps-len(substitutions),
                      substitutions=substitutions, native_fetch_overlay=False, guest_ms=guest_ms,
                      requested_guest_ms=guest_ms, guest_elapsed_ms=(self._guest_ns(status)-initial)/1_000_000,
                      host_elapsed_ms=round((time.monotonic()-start)*1000, 3),
                      fast_forward_requested=fast_forward, fast_forward_effective=False)
        self._describe_run_stop(result)
        if count is not None:
            result.update(completed=steps == count, reason=outcome)
        self._event("step" if count is not None else "run", result)
        return result
