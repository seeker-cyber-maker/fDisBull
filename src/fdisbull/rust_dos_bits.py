"""Checked word and dword bit-string and scan operands in 16-bit DOS."""

import iced_x86 as ix

from .rust_dos_access import _BITS, _memory_operand
from .rust_dos_boundary import UnqualifiedBoundary
from .rust_dos_scalar import _put, _read_register, _signed
from .rust_dos_segments import _check_cache


def _bit_encoding(ins, data, memory):
    """Check original prefixes shared by explicit shifts and bit operations."""
    n = 0
    while n < len(data) and data[n] in (0x26, 0x2e, 0x36, 0x3e, 0x66, 0x67):
        n += 1
    wide = data[:n].count(0x66)
    address32 = data[:n].count(0x67)
    if (ins.code_size != ix.CodeSize.CODE16 or len(data) != ins.len or n == len(data)
            or wide > 1 or address32 > int(memory) or n - wide - address32 > int(memory)):
        raise UnqualifiedBoundary("Unsupported bit or shift encoding or prefix")
    return data[n], bool(wide), bool(address32)


def _bit_operand(session, ins, regs, raw, *, write, size, address32, delta=0):
    memories = list(ix.InstructionInfoFactory().info(ins).used_memory())
    if len(memories) != 1:
        raise UnqualifiedBoundary("Expected one bit operand")
    modes = {ix.OpAccess.READ_WRITE: "rw"} if write else {ix.OpAccess.READ: "r"}
    operand = _memory_operand(memories[0], modes, regs, raw, scalar32=address32, byte_delta=delta)
    if operand["length"] != size or address32 != (memories[0].address_size == ix.CodeSize.CODE32):
        raise UnqualifiedBoundary("Unexpected bit operand or address width")
    if address32:
        # A negative bit displacement cannot rescue an out-of-segment
        # 32-bit base. The shared resolver also checks the selected span.
        if not 0 <= operand["offset"] - delta <= 0xffff:
            raise UnqualifiedBoundary("Bit base crosses the DOS segment boundary")
        operand["address_bits"] = 32
    else:
        segment = operand["segment"]
        _check_cache(raw, segment, regs[segment])
    linear = operand["linear"]
    pc = regs["cs"] * 16 + regs["eip"]
    if write and linear < pc + ins.len and pc < linear + size:
        raise UnqualifiedBoundary("Bit store would modify its own instruction")
    old = bytes.fromhex(session.memory({"space": "linear", "offset": linear}, length=size)["hex"])
    if len(old) != size:
        raise UnqualifiedBoundary("Incomplete bit operand")
    operand.update(before_hex=old.hex())
    return operand, int.from_bytes(old, "little")


def bit_plan(session, ins, data, regs, raw):
    """Resolve one non-wrapping bit selection or nonzero bit scan."""
    op = _BITS.get(ins.mnemonic)
    scan = op in ("BSF", "BSR")
    write = op in ("BTS", "BTR", "BTC")
    source = 1 if scan else 0
    memory = ins.op_kind(source) == ix.OpKind.MEMORY
    opcode, wide, address32 = _bit_encoding(ins, data, memory)
    if not op or opcode != 0x0f:
        raise UnqualifiedBoundary("Unsupported bit encoding or prefix")
    size = 4 if wide else 2
    delta = 0
    if not scan:
        if ins.op1_kind == ix.OpKind.IMMEDIATE8:
            bit = ins.immediate(1)
            if bit >= size * 8:
                raise UnqualifiedBoundary("Immediate bit index exceeds operand width")
        else:
            index = _read_register(regs, ins.op1_register)
            # Register destinations mask the index. Memory uses a signed
            # displacement in units of bits, including preceding elements.
            element, bit = divmod(_signed(index, size), size * 8)
            if memory:
                delta = element * size
    if memory:
        operand, value = _bit_operand(session, ins, regs, raw, write=write, size=size,
                                       address32=address32, delta=delta)
    else:
        value = _read_register(regs, ins.op_register(source))

    expected = dict(regs, eip=ins.next_ip16)
    if scan:
        if not value:
            raise UnqualifiedBoundary("Zero bit scan has an undefined destination")
        bit = (value & -value if op == "BSF" else value).bit_length() - 1
        _put(expected, ins.op0_register, bit)
        expected["eflags"] &= ~0x40
        undefined = 0x895  # OF, SF, AF, PF, CF
    else:
        mask = 1 << bit
        expected["eflags"] = (regs["eflags"] & ~1) | int(bool(value & mask))
        undefined = 0x894  # ZF is preserved, CF is the previous bit
        if op == "BTS":
            value |= mask
        elif op == "BTR":
            value &= ~mask
        elif op == "BTC":
            value ^= mask
        if write and not memory:
            _put(expected, ins.op0_register, value)
    if not memory:
        return [], expected, undefined
    operand.update(mnemonic=op, bit_index=bit, after_hex=value.to_bytes(size, "little").hex())
    return [operand], expected, undefined
