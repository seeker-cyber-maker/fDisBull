"""Private scalar searches over unpaged, conventional Rust-DOS linear RAM.

One controller owns the stopped guest. The caller identifies the task lifetime.
No allocation tracking, A20-dependent addresses, device memory or disk snapshots.
Checkpoint restore starts a new capture epoch even when RAM bytes match.
"""

import re

from .memory_search_runtime import MemorySearchSessionMixin


class RustDOSSearchMixin(MemorySearchSessionMixin):
    def _search_paused(self):
        if not getattr(self, "_history", False):
            raise ValueError("Rust-DOS searches require a project database")
        seq, registers = self._edit_context()
        system = registers.get("system") or {}
        mode = system.get("mode")
        cr0 = registers.get("cr0")
        if (mode not in ("real", "v86") or system.get("code32") is not False
                or not isinstance(cr0, str) or not re.fullmatch(r"[0-9a-fA-F]{8}", cr0)
                or int(cr0, 16) & 0x80000000):
            raise ValueError("Rust-DOS snapshots require observed unpaged 16-bit real or V86 mode")
        return dict(state_seq=seq, stop_seq=registers.get("stop_seq"), cpu_mode=mode,
                    cr0=cr0, cs=registers.get("cs"), ip=registers.get("ip"))

    def _search_mapping(self, address, length, space, observed):
        if space != "linear" or address < 0x500 or address + length > 0xA0000:
            raise ValueError("Rust-DOS searches require linear conventional RAM in 0x500..0x9ffff")
        # No in-range address sets bit 20. CR0.PG was observed clear, so no
        # page-table walk or assumption about the unobserved A20 gate is needed.
        return dict(kind="rust-dos-unpaged-linear", cpu_mode=observed["cpu_mode"],
                    cr0=observed["cr0"], a20="irrelevant-below-1MiB",
                    allocation_identity="unqualified"), []

    def _search_read(self, address, length, space):
        result = self.memory(dict(space=space, offset=hex(address)), length=length)
        return bytes.fromhex(result["hex"])

    def _search_write(self, address, replacement, expected, observed):
        self._write_memory_checked(dict(space="linear", offset=hex(address)),
                                   replacement.hex(), expected_hex=expected.hex(),
                                   capture_seq=observed["state_seq"])
