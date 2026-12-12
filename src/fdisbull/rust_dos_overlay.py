"""Bounded adapter-side register substitutions for execute-only layers.

The stock debugger has no fetch overlay. A substituted instruction is never
represented as an emulator fetch, counted as a native step, or written to RAM.
Ordinary instructions use a checked one-fetch native step.
"""
import time

from iced_x86 import Decoder

from .memory_search_runtime import _locked
from .operation_budget import request_deadline
from .rust_dos_boundary import UnqualifiedBoundary, _registers, advance, observe
from .rust_dos_probe import RustDOSProbeError


class LayerConflict(ValueError):
    """A live byte beneath an execute layer changed."""


def _condition(code, flags):
    cf, pf, zf, sf, of = (bool(flags & mask) for mask in (1, 4, 64, 128, 2048))
    even = (of, cf, zf, cf or zf, sf, pf, sf != of, zf or sf != of)
    return even[(code & 15) >> 1] != bool(code & 1)


def _substitution(data, registers):
    """Exact whitelist of flag-preserving, register-only encodings."""
    ip = registers["eip"]
    result = {"eip": (ip + len(data)) & 0xffff}
    op = data[0]
    if data == b"\x90":
        return result
    if (op in (0xeb, 0xe9) or 0x70 <= op <= 0x7f
            or len(data) == 4 and data[0] == 0x0f and 0x80 <= data[1] <= 0x8f):
        if op in (0xeb, 0xe9) or _condition(data[1] if op == 0x0f else op, registers["eflags"]):
            result["eip"] = Decoder(16, data, ip=ip).decode().near_branch16
        return result
    if op == 0xea and len(data) == 5:
        return dict(eip=int.from_bytes(data[1:3], "little"), cs=int.from_bytes(data[3:], "little"))
    if len(data) == 6 and op == 0x66:
        op = data[1]
        if not 0xb8 <= op <= 0xbf:
            raise UnqualifiedBoundary("Unsupported wide execute substitution")
        data = data[1:]
    if 0xb0 <= op <= 0xbf:
        index = (op & 3) if op < 0xb8 else (op & 7)
        register = ("eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi")[index]
        shift = 8 if 0xb4 <= op < 0xb8 else 0
        mask = ((1 << (8 * (len(data) - 1))) - 1) << shift
        result[register] = (registers[register] & ~mask) | (int.from_bytes(data[1:], "little") << shift)
        return result
    raise UnqualifiedBoundary("Execute substitution supports MOV register/immediate, NOP, direct JMP and Jcc")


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
        changes = _substitution(bytes.fromhex(before["execution_bytes"]), regs)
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
