"""Scalar searches over explicit physical or verified linear guest RAM.

One controller owns the stopped guest. The caller identifies the task lifetime.
No allocation tracking, speculative page walks, device memory or disk snapshots.
Checkpoint restore starts a new capture epoch even when RAM bytes match.
"""

import re

from .memory_rules import MemoryRuleSessionMixin
from .memory_search_runtime import MemorySearchSessionMixin, _locked
from .operation_budget import rpc_budget


class RustDOSSearchMixin(MemorySearchSessionMixin, MemoryRuleSessionMixin):
    def _memory_stop(self):
        """The wider RAM domain does not qualify DOS code, layers or register edits."""
        if not getattr(self, "_history", False):
            raise ValueError("Rust-DOS searches require a project database")
        status = self._raw_status()
        if status.get("cpu_mode") == "protected" or "memory" in status:
            from .rust_dos_ram import ram_stop
            return ram_stop(self, status)
        return self._search_paused()

    def _search_paused(self):
        if not getattr(self, "_history", False):
            raise ValueError("Rust-DOS searches require a project database")
        seq, registers = self._edit_context()
        status = self._raw_status()
        self._check_program(status)
        if status.get("paused") is not True or status.get("state_seq") != seq:
            raise ValueError("Rust-DOS paused state changed during memory observation")
        system = registers.get("system") or {}
        mode = system.get("mode")
        cr0 = registers.get("cr0")
        if (mode not in ("real", "v86") or system.get("code32") is not False
                or not isinstance(cr0, str) or not re.fullmatch(r"[0-9a-fA-F]{8}", cr0)
                or int(cr0, 16) & 0x80000000):
            raise ValueError("Rust-DOS snapshots require observed unpaged 16-bit real or V86 mode")
        return dict(state_seq=seq, stop_seq=registers.get("stop_seq"), cpu_mode=mode,
                    cr0=cr0, program=status.get("program"), cs=registers.get("cs"), ip=registers.get("ip"))

    def _search_mapping(self, address, length, space, observed):
        if space == "linear" and observed.get("address_context", {}).get("paging_enabled"):
            # Only a search snapshot carries page-table observations. Bindings
            # have no such evidence and still require a flat or physical view.
            from .rust_dos_ram import page_mapping
            return page_mapping(self, observed, address, length)
        if "address_context" in observed or "ram_bytes" in observed:
            from .rust_dos_ram import qualify
            context = dict(observed.get("address_context", observed), program=observed["program"])
            domain = qualify(context, space, address, length)
            return dict(kind="rust-dos-guest-ram", domain=domain, allocation_identity="unqualified"), []
        if space != "linear" or address < 0x500 or address + length > 0xA0000:
            raise ValueError("Rust-DOS searches require linear conventional RAM in 0x500..0x9ffff")
        # No in-range address sets bit 20. CR0.PG was observed clear, so no
        # page-table walk or assumption about the unobserved A20 gate is needed.
        return dict(kind="rust-dos-unpaged-linear", cpu_mode=observed["cpu_mode"],
                    cr0=observed["cr0"], program=observed["program"], a20="irrelevant-below-1MiB",
                    allocation_identity="unqualified"), []

    def _search_read(self, address, length, space):
        status = self._raw_status()
        if space == "physical" or status.get("cpu_mode") == "protected" or "memory" in status:
            from .rust_dos_ram import ram_stop, read_ram
            return read_ram(self, address, length, space, stop=ram_stop(self, status))
        result = self.memory(dict(space=space, offset=hex(address)), length=length)
        return bytes.fromhex(result["hex"])

    @staticmethod
    def _check_search_edit(capture, address, length):
        if capture["pages"]:
            from .rust_dos_ram import selected_pages
            selected_pages(capture["pages"], address, length)

    def _search_write(self, address, replacement, expected, observed, space, pages=()):
        if space == "physical" or observed["cpu_mode"] == "protected" or "address_context" in observed:
            from .rust_dos_ram import write_ram
            return write_ram(self, address, replacement, expected, space, observed["state_seq"], pages=pages)
        self._write_memory_checked(dict(space="linear", offset=hex(address)),
                                   replacement.hex(), expected_hex=expected.hex(),
                                   capture_seq=observed["state_seq"])

    @_locked
    @rpc_budget
    def memory_rule_run(self, rule, *, ticks, interval_ms=100, timeout_ms=10000):
        """Share the script deadline with every snapshot, write and timed resume."""
        outer = self.probe._request_deadline
        if outer is not None:
            self._rpc_deadline = min(self._rpc_deadline, outer)
        with self.probe.request_budget(self._rpc_deadline):
            return super().memory_rule_run(rule, ticks=ticks, interval_ms=interval_ms,
                                           timeout_ms=timeout_ms)

    def _rule_guest_slice(self, interval_ms, timeout_ms):
        # Deterministic resume targets absolute integer millisecond boundaries.
        # Round a fractional start up so the elapsed interval cannot be short.
        status = self._raw_status()
        if status.get("paused") is not True or not status.get("deterministic"):
            raise ValueError("Rust-DOS rules need a paused deterministic guest")
        before = self._guest_ns(status)
        duration = interval_ms + int(before % 1_000_000 != 0)
        elapsed = self.run(guest_ms=duration, timeout_ms=timeout_ms, stop_on_hook=True)
        if elapsed["outcome"] == "guest_time":
            if (elapsed.get("guest_start_ns") != before or elapsed.get("deterministic") is not True
                    or self._guest_ns(elapsed["status"]) - before < interval_ms * 1_000_000):
                raise ValueError("Rust-DOS rule slice did not establish the requested elapsed time")
        return elapsed
