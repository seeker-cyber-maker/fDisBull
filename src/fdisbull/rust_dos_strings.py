"""Predict one bounded DOS string operation at an observed instruction boundary."""

import iced_x86 as ix

from .rust_dos_access import _alu_result, _segment
from .rust_dos_boundary import UnqualifiedBoundary
from .rust_dos_trace import _native_hex

_OPS = {
    0xA4: "MOVSB", 0xA5: "MOVSW", 0xAA: "STOSB", 0xAB: "STOSW",
    0xA6: "CMPSB", 0xA7: "CMPSW", 0xAE: "SCASB", 0xAF: "SCASW",
    0xAC: "LODSB", 0xAD: "LODSW", 0xFC: "CLD", 0xFD: "STD",
}
_DF = 0x400
_SOURCE_PREFIXES = {0x26: "es", 0x2e: "cs", 0x36: "ss", 0x3e: "ds", 0x64: "fs", 0x65: "gs"}


def string_form(data, *, index32=False):
    """Recognize exact string prefixes. The default requires 16-bit indices."""
    if index32:
        if (data[:-1].count(0x67) != 1 or any(b in _SOURCE_PREFIXES for b in data[:-1])
                or data[-1] in (0xfc, 0xfd)):
            return None
        data = data.replace(b"\x67", b"", 1)
    name = _OPS.get(data[-1]) if data else None
    if not name:
        return None
    prefix = data[:-1]
    if name in ("CLD", "STD"):
        return (name, 0, None) if not prefix else None
    sources = [byte for byte in prefix if byte in _SOURCE_PREFIXES]
    if sources:
        if len(sources) != 1 or not name.startswith(("MOVS", "CMPS", "LODS")):
            return None
        prefix = prefix.replace(bytes(sources), b"", 1)
    width = 1 if name.endswith("B") else 2
    if 0x66 in prefix:
        if width != 2:
            return None
        prefix = prefix.replace(b"\x66", b"", 1)
        name, width = name[:-1] + "D", 4
    if not prefix:
        return name, width, None
    if prefix == b"\xf3" or prefix == b"\xf2" and name.startswith(("CMPS", "SCAS")):
        return name, width, prefix[0]
    return None


def string_plan(session, ins, data, regs, raw, *, max_string_bytes=256, substitution=False, index32=False,
                native_group=False):
    """Return ordered access predictions and the complete expected register state."""
    if type(max_string_bytes) is not int or not 1 <= max_string_bytes <= 65535:
        raise ValueError("max_string_bytes must be in 1..65535")
    if not ins.is_string_instruction and ins.mnemonic not in (ix.Mnemonic.CLD, ix.Mnemonic.STD):
        return None
    if index32:
        if (substitution or not ins.is_string_instruction or data[:-1].count(0x67) != 1
                or ins.has_segment_prefix or not any(
                    ins.op_kind(i) in (ix.OpKind.MEMORY_SEG_ESI, ix.OpKind.MEMORY_ESEDI)
                    for i in range(ins.op_count))):
            raise UnqualifiedBoundary("Unsupported indexed string prefix or view")
    form = string_form(data, index32=index32)
    if (not form or ins.len != len(data) or ins.code_size != ix.CodeSize.CODE16
            or ins.mnemonic != getattr(ix.Mnemonic, form[0])):
        raise UnqualifiedBoundary("Unsupported string operation or prefix")
    name, width, repeat = form
    source = next((_SOURCE_PREFIXES[b] for b in data[:-1] if b in _SOURCE_PREFIXES), None)
    if ins.segment_prefix != (getattr(ix.Register, source.upper()) if source else ix.Register.NONE):
        raise UnqualifiedBoundary("String source segment differs from its prefix")
    compare = name.startswith(("CMPS", "SCAS"))
    system = raw.get("system") or {}
    mode = system.get("mode")
    try:
        cr0 = _native_hex(raw, "cr0", 8)
    except ValueError as exc:
        raise UnqualifiedBoundary("Unverified DOS string CR0") from exc
    if (mode not in ("real", "v86") or system.get("code32") is not False
            or cr0 & 0x80000000 or bool(cr0 & 1) != (mode == "v86")
            or bool(regs["eflags"] & 0x20000) != (mode == "v86")
            or regs["eip"] + ins.len != ins.next_ip16):
        raise UnqualifiedBoundary("Unverified DOS string mode or wrapping IP")

    expected = dict(regs, eip=ins.next_ip16)
    if name in ("CLD", "STD"):
        expected["eflags"] = regs["eflags"] & ~_DF if name == "CLD" else regs["eflags"] | _DF
        return [], expected

    index_mask = 0xffffffff if index32 else 0xffff
    count = regs["ecx"] & index_mask if repeat else 1
    if native_group and (not index32 or count > 4096):
        raise UnqualifiedBoundary("Indexed native groups require at most 4096 elements")
    if count == 0:
        # No address is consumed. The caller still checks the native fetch,
        # complete register file (including flags) and next IP.
        return [], expected
    size = count * width
    # Admission bounds the full potential extent of each operand, even
    # when a conditional comparison may terminate after its first element.
    if not 1 <= size <= max_string_bytes:
        unit = "byte" if max_string_bytes == 1 else "bytes"
        raise UnqualifiedBoundary(f"String operations require a nonempty range of at most {max_string_bytes} {unit}")
    if repeat:
        expected["ecx"] &= ~index_mask
    delta = -size if regs["eflags"] & _DF else size
    operands = []
    for access, segment, index in (("r", source or "ds", "esi"), ("w", "es", "edi")):
        if (access == "r" and name.startswith(("STOS", "SCAS"))) or (access == "w" and name.startswith("LODS")):
            continue
        if segment not in regs:
            raise UnqualifiedBoundary("Missing string segment register")
        if index32 or substitution or source:
            from .rust_dos_segments import _check_cache
            _check_cache(raw, segment, regs[segment])
        else:
            _segment(raw, segment, regs[segment])
        start = regs[index] & index_mask
        # Express even descending accesses as an ascending linear RAM range.
        offset = start if delta > 0 else start - size + width
        linear = regs[segment] * 16 + offset
        if (not 0 <= offset <= 0x10000 - size
                or not native_group and not 0 <= start + delta <= 0xffff
                or linear < 0x500 or linear + size > 0xa0000):
            raise UnqualifiedBoundary("String operand leaves conventional RAM or wraps a 16-bit offset")
        if substitution and not session.runtime_base <= linear <= session.runtime_base + session.module_size - size:
            raise UnqualifiedBoundary("String operand would leave the mapped DOS image")
        if (index32 or not compare) and operands and abs(linear - operands[0]["linear"]) < size:
            raise UnqualifiedBoundary(f"Overlapping {name[:4]} operands are unsupported")
        if compare:
            access = "r"
        if access == "w":
            pc = regs["cs"] * 16 + regs["eip"]
            if linear < pc + ins.len and pc < linear + size:
                raise UnqualifiedBoundary("String destination would overwrite its own instruction")
        operands.append(dict(access=access, segment=segment, offset=offset, linear=linear,
                             length=size, mnemonic=name))
        if index32:
            operands[-1]["address_bits"] = 32
        if repeat:
            operands[-1].update(repeat_count=count, element_width=width,
                                direction="descending" if delta < 0 else "ascending",
                                first_offset=start, stop_unit="instruction")
        expected[index] = (start + delta) & 0xffffffff if native_group else regs[index] + delta

    # Validate both address spans before making any speculative data read.
    value = regs["eax"].to_bytes(4, "little")[:width] * count if name.startswith("STOS") else b""
    for operand in operands:
        address = {"space": "linear", "offset": operand["linear"]}
        old = bytes.fromhex(session.memory(address, length=size)["hex"])
        if len(old) != size:
            raise UnqualifiedBoundary("Short string operand read")
        if operand["access"] == "r":
            value = old
        operand.update(before_hex=old.hex(), after_hex=value.hex())
    if compare:
        _compare(operands, expected, regs, width, count, delta, repeat)
    if name.startswith("LODS"):
        # Snapshots are in ascending memory order, even with DF set.
        last = value[-width:] if delta > 0 else value[:width]
        mask = (1 << (8 * width)) - 1
        expected["eax"] = (regs["eax"] & ~mask) | int.from_bytes(last, "little")
    return operands, expected


def _compare(operands, expected, regs, width, count, delta, prefix):
    """Trim speculative reads to the compared span and check final CMP flags."""
    sources = [bytes.fromhex(op["before_hex"]) for op in operands]
    accumulator = regs["eax"].to_bytes(4, "little")[:width]
    for used in range(1, count + 1):
        start = (used - 1 if delta > 0 else count - used) * width
        left = sources[0][start:start + width] if len(sources) == 2 else accumulator
        right = sources[-1][start:start + width]
        if (left == right) != (prefix == 0xf3):
            break
    _, flags, _ = _alu_result("CMP", int.from_bytes(left, "little"), int.from_bytes(right, "little"),
                              1 << (width * 8 - 1), regs["eflags"], 0)
    expected["eflags"] = flags
    if prefix is not None:
        expected["ecx"] = regs["ecx"] - used
    # CMPS can read ES:SI and ES:DI. The operand role selects the
    # index even when both spans have the same segment.
    indexes = ("esi", "edi") if len(operands) == 2 else ("edi",)
    for op, source, index in zip(operands, sources, indexes, strict=True):
        size = used * width
        trim = 0 if delta > 0 else (count - used) * width
        expected[index] = (regs[index] + (size if delta > 0 else -size)) & 0xffffffff
        value = source[trim:trim + size].hex()
        op.update(linear=op["linear"] + trim, offset=op["offset"] + trim, length=size,
                  before_hex=value, after_hex=value, eflags_before=regs["eflags"], eflags_after=flags)
        if prefix is not None:
            op.update(repeat_count=used, requested_count=count, repeat="repe" if prefix == 0xf3 else "repne")
