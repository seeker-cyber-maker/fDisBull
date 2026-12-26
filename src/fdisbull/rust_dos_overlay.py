"""Execute-only layers with paused edits or a negotiated one-instruction fetch."""
import time

from iced_x86 import Code, Decoder, FlowControl, InstructionInfoFactory, Mnemonic, OpKind, RegisterExt

from .memory_search_runtime import _locked
from .operation_budget import request_deadline
from .rust_dos_access import _check_result, _instruction_plan, _segment, _verify_mov_access
from .rust_dos_boundary import UnqualifiedBoundary, _registers, advance, observe
from .rust_dos_native_fetch import _same, can_replace, guarded_step
from .rust_dos_probe import RustDOSProbeError
from .rust_dos_strings import string_form, string_plan


_SEGMENT_SOURCES = {Code.PUSHW_CS, Code.PUSHW_DS, Code.PUSHW_ES, Code.PUSHW_SS,
                    Code.PUSHW_FS, Code.PUSHW_GS, Code.MOV_RM16_SREG}


class LayerConflict(ValueError):
    """A live byte beneath an execute layer changed."""


def _plan_substitution(data, registers, *, session=None, raw=None):
    """Qualify the effective opcode while keeping its data view in physical RAM."""
    ip = registers["eip"]
    ins = Decoder(16, data, ip=ip).decode()
    if ins.is_invalid or ins.len != len(data) or ip + len(data) > 0xffff:
        raise UnqualifiedBoundary("Execute substitution needs one complete instruction")
    segments = any(RegisterExt.is_segment_register(ins.op_register(i)) for i in range(ins.op_count))
    # Segment loads can change hidden caches even when the selector
    # matches. Only source forms checked by segment_plan are admissible.
    if ins.code in _SEGMENT_SOURCES:
        if session is None or raw is None:
            raise UnqualifiedBoundary("Execute substitution needs a live segment context")
    elif segments or ins.mnemonic in (Mnemonic.LDS, Mnemonic.LES, Mnemonic.LFS, Mnemonic.LGS):
        raise UnqualifiedBoundary("Unsupported execute substitution segment operand")
    if session is None and (ins.is_string_instruction or ins.mnemonic in (Mnemonic.CLD, Mnemonic.STD)
                            or ins.is_jmp_far or ins.is_call_far):
        raise UnqualifiedBoundary("Execute substitution needs a live DOS context")
    if session is None and (ins.is_stack_instruction or ins.flow_control == FlowControl.INDIRECT_BRANCH
                            or list(InstructionInfoFactory().info(ins).used_memory())):
        raise UnqualifiedBoundary("Execute substitution needs a live memory context")
    # Iced folds duplicate prefixes. Check each size and segment override
    # before dispatch, restricting 67h to a live explicit scalar operand.
    index = 0
    while index < len(data) and data[index] in (0x26, 0x2e, 0x36, 0x3e, 0x64, 0x65, 0x66, 0x67):
        index += 1
    prefix = data[:index]
    address32 = prefix.count(0x67)
    form = string_form(data) if ins.is_string_instruction else None
    repeat = form is not None and form[2] is not None
    if (index == len(data) or data[index] == 0xf0
            or (data[index] in (0xf2, 0xf3) and not repeat)
            or prefix.count(0x66) > 1 or address32 > 1
            or index - prefix.count(0x66) - address32 > int(session is not None)
            or address32 and (session is None or raw is None or segments
                              or not any(ins.op_kind(i) == OpKind.MEMORY for i in range(ins.op_count)))):
        raise UnqualifiedBoundary("Unsupported execute substitution prefix")
    try:
        if ins.is_string_instruction:
            operands, expected = string_plan(session, ins, data, registers, raw, substitution=True)
            undefined = 0
        else:
            operands, expected, undefined = _instruction_plan(session, ins, data, registers, raw)
        if address32 and (len(operands) != 1 or operands[0].get("address_bits") != 32):
            raise UnqualifiedBoundary("Expected one checked 32-bit scalar address")
    except UnqualifiedBoundary as error:
        raise UnqualifiedBoundary(f"Execute substitution refused: {error}") from error
    if any(expected.get(k) != registers.get(k) for k in ("ss", "ds", "es", "fs", "gs")):
        raise UnqualifiedBoundary("Execute substitution cannot replace a data segment")
    if undefined:
        expected["eflags"] = (expected["eflags"] & ~undefined) | (registers["eflags"] & undefined)
    changes = {k: v for k, v in expected.items() if registers[k] != v or k == "eip"}
    return changes, undefined, operands


def _substitution(data, registers):
    return _plan_substitution(data, registers)[0]


def _native_flag_changes(before, changes, undefined):
    """Keep the architectural mask but verify this interpreter's concrete flags."""
    if not undefined:
        return changes
    code = bytes.fromhex(before["execution_bytes"])
    logic = (Mnemonic.AND, Mnemonic.OR, Mnemonic.XOR, Mnemonic.TEST)
    if undefined != 0x10 or Decoder(16, code).decode().mnemonic not in logic:
        raise UnqualifiedBoundary("Unqualified native fetch flag effect")
    # A paused substitution preserves AF. The Rust-DOS logic handler clears
    # it. Verify this behavior even when AF is the only bit that changes.
    original = before["registers"]["eflags"]
    flags = changes.get("eflags", original) & ~0x10
    result = changes.copy()
    if flags == original:
        result.pop("eflags", None)
    else:
        result["eflags"] = flags
    return result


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
            raise ValueError("Execute substitutions require a bounded run, step or layered trace")

    def _substitution_ranges(self, before, operands):
        """Reject effects outside the module and writes into a guarded layer."""
        pc = before["registers"]["cs"] * 16 + before["registers"]["eip"]
        length = len(bytes.fromhex(before["execution_bytes"]))
        for op in operands:
            start, size = op["linear"], op["length"]
            if not self.runtime_base <= start <= self.runtime_base + self.module_size - size:
                raise UnqualifiedBoundary("Execute substitution data would leave the mapped DOS image")
            if "w" in op["access"]:
                if any((pc <= addr < pc + length or addr in self._overlay
                        or addr - self.delta in self._ram_applied) for addr in range(start, start + size)):
                    raise UnqualifiedBoundary("Execute substitution cannot write to a guarded layer or its own code")
                if self._raw_status().get("watchpoints") != 0:
                    raise UnqualifiedBoundary("Execute substitution data edits cannot trigger native value watches")
            # Compare a fresh sample even when the predicted store is a no-op.
            actual = self.memory({"space": "linear", "offset": start}, length=size)
            if actual["hex"] != op["before_hex"]:
                raise UnqualifiedBoundary("Execute substitution data changed before dispatch")

    def _apply_substitution(self, before, *, deadline=None):
        regs = before["registers"]
        raw = self.probe.registers()
        if (_registers(raw) != regs
                or any(raw.get(k) != before[k] for k in ("state_seq", "stop_seq"))):
            raise UnqualifiedBoundary("Stopped guest changed before execute substitution")
        changes, undefined, operands = _plan_substitution(
            bytes.fromhex(before["execution_bytes"]), regs, session=self, raw=raw)
        target = changes.get("cs", regs["cs"]) * 16 + changes["eip"]
        if not self.runtime_base <= target < self.runtime_base + self.module_size:
            raise UnqualifiedBoundary("Execute substitution would leave the mapped DOS image")
        self._substitution_ranges(before, operands)
        initial = self._raw_status()
        if (initial.get("paused") is not True or any(initial[k] != before[k] for k in
                ("state_seq", "stop_seq", "icount", "program", "cpu_mode"))):
            raise UnqualifiedBoundary("Paused state changed before execute substitution")
        guest_ns = self._guest_ns(initial)
        caches = raw["system"]["segments"]
        seq = before["state_seq"]
        written = 0
        fetch = None
        endpoint = before
        native = can_replace(self, before, initial)
        if native:
            changes = _native_flag_changes(before, changes, undefined)
            if deadline is None:
                deadline = self.probe._request_deadline
            endpoint, raw, fetch = guarded_step(
                self, before, initial, branch_ip=changes["eip"], operands=operands,
                timeout=5.0 if deadline is None else deadline - time.monotonic())
        try:
            if native and fetch.get("data") is not None:
                _verify_mov_access(fetch, operands)
                # A completed store transfers its full width, even when RAM is unchanged.
                written = operands[0]["length"]
            if not native:
                for op in operands:
                    if "w" not in op["access"] or op["after_hex"] == op["before_hex"]:
                        continue
                    reply = self._write_memory_checked(
                        {"space": "linear", "offset": op["linear"]}, op["after_hex"],
                        expected_hex=op["before_hex"], capture_seq=seq)
                    if type(reply.get("state_seq")) is not int or reply["state_seq"] <= seq:
                        raise RustDOSProbeError("Missing state transition after substituted store")
                    seq = reply["state_seq"]
                    written += op["length"]
                self._checked_cpu_write(seq, changes)
                raw = self.probe.registers()
            # A register edit may only reload CS for a far transfer. Preserve
            # the complete cache used for each address and selector source.
            for name, cache in caches.items():
                if name not in changes and raw["system"]["segments"].get(name) != cache:
                    raise RustDOSProbeError("Execute substitution changed a segment cache")
            memory = []
            for op in operands:
                location = {"space": "linear", "offset": op["linear"]}
                value = self.memory(location, length=op["length"])["hex"]
                memory.append((op, bytes.fromhex(value)))
                _segment(raw, op["segment"], regs[op["segment"]])
                op.update(changed=op["before_hex"] != value, hardware_bus_observed=False,
                          native_fetch=native, instruction=before["address"],
                          project_instruction=before["project_address"],
                          execution_bytes=before["execution_bytes"],
                          evidence=("guarded native fetch with checked data readback" if native else
                                    "paused execute substitution with checked data readback"))
                if "native_data_access" in op:
                    op["evidence"] = "interpreter MOV store under guarded fetch with checked RAM readback"
            # Check the full endpoint for both native and paused operations.
            _check_result({**regs, **changes}, _registers(raw), 0, memory)
            _segment(raw, "cs", changes.get("cs", regs["cs"]))
            status = self._raw_status()
            elapsed = self._guest_ns(status) - guest_ns
            if (status.get("paused") is not True or status["icount"] != before["icount"] + int(native)
                    or elapsed < 0 or (not native and elapsed != 0)
                    or status["state_seq"] != raw.get("state_seq") or status["state_seq"] <= seq
                    or status["program"] != before["program"] or status["cpu_mode"] != before["cpu_mode"]
                    or status["stop_seq"] != raw.get("stop_seq")
                    or status["stop_seq"] != endpoint["stop_seq"]
                    or native and any(not _same(status.get(k), endpoint[k]) for k in ("instance", "current_psp", "stop"))):
                raise RustDOSProbeError("Execute substitution changed unrelated CPU state")
        except BaseException as error:
            # The data and CPU updates are distinct RPCs. Any uncertain
            # reply makes the paused machine unusable.
            if not self.closed:
                self._close_after_error(error)
            raise
        return status, dict(project_address=before["project_address"], ram_bytes=before["ram_bytes"],
                            execution_bytes=before["execution_bytes"], changes=changes,
                            undefined_eflags_mask=undefined, patch_bytes_written=0,
                            guest_elapsed_ns=elapsed, native_cycles=None if native else 0, timing_reproduced=False,
                            data_accesses=[op for op in operands if op["access"] != "none"],
                            native_fetch=native, guest_ram_bytes_written=written, generation=self._layer_generation,
                            **({"fetch": fetch} if native else {}))

    @_locked
    def _run_overlay(self, *, guest_ms, timeout_ms, fast_forward, count=None):
        start = time.monotonic()
        deadline = request_deadline(self, timeout_ms)
        if self.probe._request_deadline is not None:
            deadline = min(deadline, self.probe._request_deadline)
        with self.probe.request_budget(deadline):
            return self._overlay_steps(start, deadline, guest_ms, fast_forward, count)

    def _overlay_steps(self, start, deadline, guest_ms, fast_forward, count):
        controls = self._native_control_ids()
        points = {self._runtime_linear(k): k for k in controls if not k.startswith("wp:")}
        status = self._raw_status()
        initial = self._guest_ns(status)
        substitutions = []
        limit = 128 if count is None else min(count, 128)
        outcome, reason = "instruction_budget", None
        steps = 0
        last_transition = None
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
                status, change = self._apply_substitution(before, deadline=deadline)
                last_transition = "native_fetch" if change["native_fetch"] else "paused_substitution"
                substitutions.append(change)
                steps += 1
                pc = self._runtime_linear(status["cs_ip"])
                if pc in points:
                    outcome = "breakpoint"
                    reason = dict(kind=outcome, breakpoint_id=points[pc], dispatch="paused_rpc")
                    break
            else:
                step = advance(self, before, timeout_ms=remaining, verify_stops=True)
                last_transition = "native_step"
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
        fetched = sum(change["native_fetch"] for change in substitutions)
        result = dict(run=self.run_id, backend=self.backend_name, state="paused", paused=True,
                      outcome=outcome, status=status, timed_out=outcome == "timeout", hook_hits=[],
                      stop_reason=reason, steps=steps, native_steps=steps - len(substitutions) + fetched,
                      substitutions=substitutions, native_fetch_overlay=bool(fetched), native_fetch_steps=fetched,
                      guest_ms=guest_ms,
                      last_transition=last_transition,
                      requested_guest_ms=guest_ms, guest_elapsed_ms=(self._guest_ns(status)-initial)/1_000_000,
                      host_elapsed_ms=round((time.monotonic()-start)*1000, 3),
                      fast_forward_requested=fast_forward, fast_forward_effective=False)
        self._describe_run_stop(result)
        if count is not None:
            result.update(completed=steps == count, reason=outcome, requested_steps=count)
        self._execution_event("step" if count is not None else "run", result)
        return result
