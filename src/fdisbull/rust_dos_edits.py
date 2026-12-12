"""Checked, transient edits in an owned, stopped DOS session."""

import re

from .rust_dos_probe import RustDOSEditConflict, RustDOSProbeError


_GENERAL = frozenset(("ax", "bx", "cx", "dx", "si", "di"))


def _word(value):
    if isinstance(value, str) and re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]{1,4}", value):
        value = int(value, 16)
    if type(value) is not int or not 0 <= value <= 0xFFFF:
        raise ValueError("Expected a 16-bit integer or hexadecimal register string")
    return value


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
        except RustDOSEditConflict as error:
            raise ValueError("Expected memory bytes or paused state differ, edit refused") from error
        except BaseException as error:
            self._close_after_error(error)
            raise
        result = dict(address=query, before_hex=expected.hex(), after_hex=observed,
                      assistance="diagnostic memory edit", static_version_unchanged=True)
        self._event("write-memory", result)
        return result

    def write_registers(self, registers):
        """Edit only non-stack 16-bit general registers, all in a single request."""
        if not isinstance(registers, dict) or not registers or set(registers) - _GENERAL:
            raise ValueError("Register edits accept only ax, bx, cx, dx, si and di")
        expected, values = {}, {}
        for name, change in registers.items():
            if not isinstance(change, dict) or set(change) != {"expected", "value"}:
                raise ValueError("Each register edit requires expected and value")
            expected[name] = _word(change["expected"])
            values[name] = f'{_word(change["value"]):04X}'
        seq, before = self._edit_context()
        if any(_word(before.get(name)) != value for name, value in expected.items()):
            raise ValueError("Expected register value differs, edit refused")
        try:
            reply = self.probe.write_registers(values, state_seq=seq)
            _, after = self._edit_context()
            for name in _GENERAL.union(("bp", "sp", "cs", "ip", "ds", "es", "ss", "fs", "gs", "flags")):
                target = _word(values.get(name, before.get(name)))
                if _word(after.get(name)) != target or _word(reply.get(name)) != target:
                    raise RustDOSProbeError(f"Register edit readback mismatch for {name}")
        except RustDOSEditConflict as error:
            raise ValueError("Paused state changed, register edit refused") from error
        except BaseException as error:
            self._close_after_error(error)
            raise
        result = dict(before=before, after=after, assistance="diagnostic register edit",
                      static_version_unchanged=True)
        self._event("write-registers", result)
        return result
