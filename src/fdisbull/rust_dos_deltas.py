"""Guarded Rust-DOS CPU and selected conventional RAM experiments."""

from hashlib import sha256

from .debug_cpu_deltas import CpuDeltaSessionMixin
from .operation_budget import request_deadline
from .rust_dos_boundary import _registers, advance, observe
from .rust_dos_probe import RustDOSEditConflict, RustDOSProbeError


class RustDOSDeltaMixin(CpuDeltaSessionMixin):
    _delta_unit = "native step between observed PCs"
    _delta_scope = "selected conventional RAM and exposed x86 registers in unpaged 16-bit DOS"
    _delta_registers = (CpuDeltaSessionMixin._delta_registers - {"flags"}) | {"eflags"}

    def _rust_before_mutation(self, method):
        if method == "POST /api/state/save":
            self._cpu_delta_before_call("state.save")
            return
        if method.startswith("GET "):
            if (getattr(self, "_cpu_delta_history", None) or {}).get("frozen"):
                raise ValueError("CPU delta partial state is frozen, capture refused")
            return
        try:
            self._cpu_delta_before_call(method)
        except ValueError as error:
            # The live checked-edit adapter distinguishes pre-dispatch
            # conflicts from uncertain writes requiring process teardown.
            if method in ("PUT /api/memory", "PUT /api/registers"):
                raise RustDOSEditConflict(str(error)) from error
            raise RustDOSProbeError(str(error)) from error
        self._rewind_before_call(method)

    def _cpu_delta_native(self):
        if self.closed or not getattr(self, "_history", False):
            raise ValueError("Rust-DOS CPU deltas require a live project database session")

    def _cpu_delta_admit(self):
        self._require_native_execution()
        self._require_no_ranges()
        self._check_checkpoint_guards()
        self._search_paused()
        if (self._raw_status().get("quiescent") is not True or getattr(self, "_layers", None)
                or getattr(self, "_hooks", None) or getattr(self, "_keyboard_leases", None)
                or self._mouse_leases or (getattr(self, "_frame_timeline", None) or {}).get("mixed_frozen")):
            raise ValueError("CPU deltas require a quiescent guest without layers, hooks or held inputs")

    def _cpu_delta_cpu(self, snapshot):
        registers = _registers(snapshot)
        if registers["eip"] > 0xffff:
            raise ValueError("CPU deltas require a 16-bit DOS instruction pointer")
        return registers

    def _cpu_delta_save_anchor(self, max_bytes):
        before = self._search_paused()
        registers = self.registers()
        checkpoint = self._capture_native_checkpoint(max_bytes=max_bytes)
        if before != self._search_paused() or registers["state_seq"] != before["state_seq"]:
            raise ValueError("Rust-DOS guest changed during recovery checkpoint capture")
        checkpoint["metadata"].update(registers=registers, disk_manifest=self._disk_manifest())
        return self._artifact("cpu-delta-recovery.sav", "state", checkpoint["data"], checkpoint["metadata"])

    def _cpu_delta_observe(self, history):
        before = self._search_paused()
        raw = self.probe.registers()
        ram = []
        for region in history["ranges"]:
            runtime = int(region["address"], 16) + self.delta
            if runtime < 0x500:
                raise ValueError("CPU delta range overlaps the BIOS data area")
            observed = self.memory({"space": "linear", "offset": runtime}, length=region["length"])
            ram.append(bytes.fromhex(observed["hex"]))
        if raw.get("state_seq") != before["state_seq"] or self._search_paused() != before:
            raise ValueError("Rust-DOS paused state changed during CPU delta observation")
        return self._cpu_delta_cpu(raw), ram

    def _cpu_delta_trace_step(self, before_cpu, timeout_ms):
        before = observe(self)
        if before["registers"] != before_cpu:
            raise ValueError("CPU changed before the Rust-DOS delta fetch")
        step = advance(self, before, timeout_ms=timeout_ms, retain=True)
        if step.get("reason") != "step" or not step.get("trace_artifact"):
            raise ValueError("CPU delta requires one verified Rust-DOS step")
        after = observe(self)
        if (after["stop_seq"] != step["stop_seq"] or after["icount"] != step["icount"]
                or after["registers"] != _registers(step["registers"])):
            raise ValueError("CPU delta step does not match stopped register readback")
        artifact = step["trace_artifact"]
        row = self.project.db.execute(
            "SELECT data,sha256 FROM debug_artifacts WHERE id=? AND run=? AND kind='trace'",
            (artifact, self.run_id)).fetchone()
        if row is None or sha256(row["data"]).hexdigest() != row["sha256"]:
            raise ValueError("CPU delta trace artifact identity mismatch")
        return dict(artifact=artifact, sha256=row["sha256"]), after["address"]

    def cpu_delta_record(self, count=1, timeout_ms=10000):
        deadline = request_deadline(self, timeout_ms)
        outer = self.probe._request_deadline
        with self.probe.request_budget(deadline if outer is None else min(outer, deadline)):
            return super().cpu_delta_record(count=count, timeout_ms=timeout_ms)

    def _cpu_delta_prepare_restore(self, current, target):
        if (current["eflags"] ^ target["eflags"]) & 0x20000:
            raise ValueError("CPU delta cannot change virtual-8086 mode")
        if self._cpu_delta_cpu(self.probe.registers()) != current:
            raise ValueError("CPU changed before Rust-DOS delta restore")

    def _cpu_delta_write_memory(self, history, change):
        base = int(history["ranges"][change["range"]]["address"], 16)
        address = {"space": "linear", "offset": base + self.delta + change["offset"]}
        self.write_memory(address, change["after_hex"], expected_hex=change["before_hex"])

    def _cpu_delta_write_registers(self, current, changes):
        seq, raw = self._edit_context()
        if self._cpu_delta_cpu(raw) != current:
            raise ValueError("CPU changed during Rust-DOS delta restore")
        self._checked_cpu_write(seq, changes)

    def _cpu_delta_load_anchor(self, history):
        anchor = history["anchor"]
        result = self.load_state(anchor["artifact"], expected_sha256=anchor["sha256"])
        try:
            if self._cpu_delta_observe(history) != (history["initial_cpu"], history["initial_ram"]):
                raise ValueError("CPU delta anchor readback mismatch")
        except BaseException as error:
            self._close_after_error(error)
            raise
        return result
