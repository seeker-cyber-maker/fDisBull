"""Predict scalar Group 2 instructions at a checked 16-bit DOS boundary."""

import iced_x86 as ix

from .rust_dos_access import _field, _memory_operand
from .rust_dos_boundary import UnqualifiedBoundary
from .rust_dos_stack import check_stack_segment


_NAMES = {getattr(ix.Mnemonic, name): name
          for name in ("SHL", "SHR", "SAR", "ROL", "ROR", "RCL", "RCR")}
_PREFIXES = {0x26, 0x2e, 0x36, 0x3e, 0x66}


def _shift_result(op, value, width, count, flags):
    """Return destination, FLAGS, undefined mask and DOSBox-X data visit."""
    count &= 31
    if not count:
        return value, flags, 0, False
    sign = 1 << (width - 1)
    mask = (sign << 1) - 1
    # OF uses the masked count, before any reduction by the rotation period.
    undefined = 0 if count == 1 else 0x800
    if op in ("RCL", "RCR") and count % (width + 1) == 0:
        # Full turns through carry skip the access. ROL/ROR by the operand
        # width instead visit the operand and set CF even for an equal result.
        return value, flags, undefined, False

    original = value
    carry = flags & 1
    left = op in ("SHL", "ROL", "RCL")
    for _ in range(count):
        if left:
            if op == "RCL":
                incoming = carry
            else:
                incoming = int(bool(value & sign)) if op == "ROL" else 0
            carry = int(bool(value & sign))
            value = ((value << 1) & mask) | incoming
        else:
            if op == "SAR":
                incoming = value & sign
            elif op == "RCR":
                incoming = carry * sign
            else:
                incoming = (value & 1) * sign if op == "ROR" else 0
            carry = value & 1
            value = (value >> 1) | incoming

    flags = (flags & ~1) | carry
    if op in ("SHL", "SHR", "SAR"):
        undefined |= 0x10  # AF
        if count >= width and op != "SAR":
            undefined |= 1  # CF
        flags &= ~0xc4
        if value & sign:
            flags |= 0x80
        if not value:
            flags |= 0x40
        if (value & 0xff).bit_count() % 2 == 0:
            flags |= 4
    if count == 1:
        if left:
            overflow = bool(value & sign) != bool(carry)
        elif op in ("ROR", "RCR"):
            overflow = bool((value ^ (value << 1)) & sign)
        else:
            overflow = op == "SHR" and bool(original & sign)
        flags = (flags & ~0x800) | (0x800 if overflow else 0)
    return value, flags, undefined, True


def shift_plan(session, ins, data, regs, raw):
    """Check one scalar shift/rotate with implicit one, imm8 or CL count."""
    op = _NAMES.get(ins.mnemonic)
    if op is None:
        return None
    memory = ins.op0_kind == ix.OpKind.MEMORY
    # Allow only a single useful operand-size or segment override of each kind.
    index = 0
    while index < len(data) and data[index] in _PREFIXES:
        index += 1
    prefixes = data[:index]
    if (ins.code_size != ix.CodeSize.CODE16 or len(data) != ins.len or index >= len(data)
            or data[index] not in (0xc0, 0xc1, 0xd0, 0xd1, 0xd2, 0xd3)
            or prefixes.count(0x66) > 1 or index - prefixes.count(0x66) > int(memory)
            or 0x66 in prefixes and not data[index] & 1
            or ins.op_count != 2 or not (memory or ins.op0_kind == ix.OpKind.REGISTER)):
        raise UnqualifiedBoundary("Unsupported shift encoding or prefix")
    if ins.op1_kind == ix.OpKind.IMMEDIATE8:
        count = ins.immediate(1)
    elif ins.op1_kind == ix.OpKind.REGISTER and ins.op1_register == ix.Register.CL:
        count = regs["ecx"] & 0xff
    else:
        raise UnqualifiedBoundary("Unsupported shift count")

    if memory:
        memories = list(ix.InstructionInfoFactory().info(ins).used_memory())
        if len(memories) != 1:
            raise UnqualifiedBoundary("Expected one shift operand")
        operand = _memory_operand(memories[0], {ix.OpAccess.READ_WRITE: "rw"}, regs, raw)
        if operand["segment"] == "ss":
            check_stack_segment(raw, regs["ss"])
        size = operand["length"]
        old = bytes.fromhex(session.memory({"space": "linear", "offset": operand["linear"]},
                                           length=size)["hex"])
        if len(old) != size:
            raise UnqualifiedBoundary("Incomplete shift operand")
        value = int.from_bytes(old, "little")
    else:
        name, shift, size = _field(ins.op0_register)
        mask = (1 << (size * 8)) - 1
        value = (regs[name] >> shift) & mask

    value, flags, undefined, visit = _shift_result(op, value, size * 8, count, regs["eflags"])
    expected = dict(regs, eip=ins.next_ip16, eflags=flags)
    if not memory:
        expected[name] = (regs[name] & ~(mask << shift)) | (value << shift)
        return [], expected, undefined
    operand.update(mnemonic=op, before_hex=old.hex(), after_hex=value.to_bytes(size, "little").hex(),
                   shift_count=count, masked_count=count & 31)
    if not visit:
        operand["access"] = "none"
    return [operand], expected, undefined
