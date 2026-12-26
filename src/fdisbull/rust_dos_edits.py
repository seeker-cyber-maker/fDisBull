"""Checked, transient edits in an owned, stopped DOS session."""

import re

from .debug_state import REGISTERS, integer, validate_edits
from .rust_dos_boundary import _registers
from .rust_dos_probe import RustDOSEditConflict, RustDOSProbeError


_GENERAL = frozenset(("ax", "bx", "cx", "dx", "si", "di"))


def _word(value):
    if isinstance(value, str) and re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]{1,4}", value):
        value = int(value, 16)
    if type(value) is not int or not 0 <= value <= 0xFFFF:
        raise ValueError("Expected a 16-bit integer or hexadecimal register string")
    return value


def register_plan(registers):
    """Accept the DOSBox fork names and the original Rust-DOS word aliases."""
    if not isinstance(registers, dict) or not registers:
        raise ValueError("Register edits require an expected/value mapping")
    expected, values = {}, {}
    for name, change in registers.items():
        if not isinstance(change, dict) or set(change) != {"expected", "value"}:
            raise ValueError("Each register edit requires expected and value")
        if name in _GENERAL:
            if "e"+name in registers:
                raise ValueError("Overlapping word and dword register edits")
            parse = _word
        else:
            validate_edits([], {name: change})
            parse = integer
        expected[name] = parse(change["expected"])
        values[name] = parse(change["value"])
    return expected, values


def _edit_address(session, address, length):
    query, _ = session._address_string(address, length=length)
    segment, _, offset = query.partition(":")
    if segment.lower() == "lin" and re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]{1,5}", offset):
        linear = int(offset, 16)
        runtime = dict(space="linear", offset=offset)
    else:
        segment, offset = _word(segment), _word(offset)
        if offset + length > 0x10000:
            raise ValueError("Memory edit crosses a segment boundary")
        linear = segment * 16 + offset
        runtime = dict(space="segmented", segment=f"{segment:04X}", offset=f"{offset:04X}")
    if linear < 0x500 or linear + length > 0xA0000:
        raise ValueError("Memory edits require conventional DOS RAM above the BIOS data area")
    return query, runtime


class RustDOSEditsMixin:
    def _edit_context(self):
        status = self._raw_status()
        self._check_program(status)
        if status.get("paused") is not True or status.get("cpu_mode") not in ("real", "v86"):
            raise ValueError("Edits require a paused real-mode or V86 DOS guest")
        seq = status.get("state_seq")
        if type(seq) is not int or seq < 0:
            raise RustDOSProbeError("Missing paused state sequence")
        registers = self.probe.registers()
        if registers.get("state_seq") != seq or registers.get("system", {}).get("code32"):
            raise RustDOSProbeError("Expected a stable paused 16-bit DOS register snapshot")
        return seq, registers

    def write_memory(self, address, data_hex, *, expected_hex):
        """Compare and replace bytes without changing the project version."""
        return self._write_memory_checked(address, data_hex, expected_hex=expected_hex)

    def _write_memory_checked(self, address, data_hex, *, expected_hex, capture_seq=None):
        if any(not isinstance(v, str) or len(v) > 3 * 65536 for v in (data_hex, expected_hex)):
            raise ValueError("Expected bounded hexadecimal byte strings")
        data, expected = bytes.fromhex(data_hex), bytes.fromhex(expected_hex)
        if not 1 <= len(data) <= 65536 or len(expected) != len(data):
            raise ValueError("Memory edits require equal lengths between 1 and 65536 bytes")
        query, runtime = _edit_address(self, address, len(data))
        seq, _ = self._edit_context()
        if capture_seq is not None and seq != capture_seq:
            raise ValueError("Paused state changed since memory capture, edit refused")
        try:
            reply = self.probe.write_memory(query, data.hex(), expected_hex=expected.hex(), state_seq=seq)
            observed = self.memory(runtime, length=len(data))["hex"]
            if (reply.get("ok") is not True or reply.get("written") != len(data)
                    or bytes.fromhex(reply.get("old", "")) != expected
                    or bytes.fromhex(reply.get("new", "")) != data or observed != data.hex()):
                raise RustDOSProbeError("Memory write readback mismatch")
            if getattr(self, "_watch_ranges", None):
                self._resample_wide_after_edit(reply)
        except RustDOSEditConflict as error:
            raise ValueError("Expected memory bytes or paused state differ, edit refused") from error
        except BaseException as error:
            self._close_after_error(error)
            raise
        result = dict(address=query, before_hex=expected.hex(), after_hex=observed,
                      state_seq=reply.get("state_seq"),
                      assistance="diagnostic memory edit", static_version_unchanged=True)
        self._event("write-memory", result)
        return result

    def write_registers(self, registers):
        """Guard competing edits and verify full register aliases on a stock server."""
        expected, values = register_plan(registers)
        seq, before = self._edit_context()
        if any(name not in before or int(before[name], 16) != value for name, value in expected.items()):
            raise ValueError("Expected register value differs, edit refused")
        # Legacy protocol fixtures expose only word registers. Wide edits
        # require the complete native CPU record before any change.
        wide = "eax" in before or bool(values.keys() & REGISTERS)
        if wide:
            target = _registers(before)
            for key, value in values.items():
                full = "e"+key if key in _GENERAL or key == "flags" else key
                target[full] = (target[full] & 0xffff0000 | value) if key != full else value
        payload = {k: f"{v:04X}" if k in _GENERAL else v for k, v in values.items()}
        try:
            reply = self.probe.write_registers(payload, state_seq=seq)
            _, after = self._edit_context()
            if wide:
                if _registers(after) != target or _registers(reply) != target:
                    raise RustDOSProbeError("Register edit readback mismatch")
            else:
                for key in _GENERAL.union(("bp", "sp", "cs", "ip", "ds", "es", "ss", "fs", "gs", "flags")):
                    wanted = values.get(key, _word(before.get(key)))
                    if _word(after.get(key)) != wanted or _word(reply.get(key)) != wanted:
                        raise RustDOSProbeError(f"Register edit readback mismatch for {key}")
        except RustDOSEditConflict as error:
            raise ValueError("Paused state changed, register edit refused") from error
        except BaseException as error:
            self._close_after_error(error)
            raise
        result = dict(before=before, after=after, assistance="diagnostic register edit",
                      static_version_unchanged=True)
        self._event("write-registers", result)
        return result
