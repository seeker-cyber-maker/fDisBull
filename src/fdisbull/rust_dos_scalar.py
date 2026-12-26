"""Predict scalar 16-bit DOS instructions from a paused register and RAM snapshot.

Both checked native steps and execute layers use the old inputs, including
when the destination is also an address register. Undefined flag bits are
separate from the prediction so native comparison can ignore just those bits.
"""

import iced_x86 as ix

from .rust_dos_access import _ALU, _IMMEDIATES, _alu_result, _field, _memory_operand
from .rust_dos_boundary import UnqualifiedBoundary, condition_taken


_SETCC = {getattr(ix.Mnemonic, "SET" + suffix): n for n, suffix in enumerate(
    ("O", "NO", "B", "AE", "E", "NE", "BE", "A", "S", "NS", "P", "NP", "L", "GE", "LE", "G"))}
_DECIMAL = ("DAA", "DAS", "AAA", "AAS", "AAM", "AAD")
_NAMES = {getattr(ix.Mnemonic, name): name for name in (
    "MOV", "MOVSX", "MOVZX", "XCHG", "NOT", "NEG", "INC", "DEC", "MUL", "IMUL", "DIV", "IDIV",
    "CBW", "CWD", "CWDE", "CDQ", "LAHF", "SAHF", "NOP", "XLATB", *_DECIMAL)}
_NAMES.update(_ALU)
_NAMES.update({name: label for label, name in vars(ix.Mnemonic).items()
               if label.startswith("SET") and name in _SETCC})


def _mask(width):
    return (1 << (8 * width)) - 1


def _signed(value, width):
    sign = 1 << (8 * width - 1)
    return (value ^ sign) - sign


def _read_register(regs, reg):
    key, offset, width = _field(reg)
    return regs[key] >> offset & _mask(width)


def _put(regs, reg, value):
    key, offset, width = _field(reg)
    mask = _mask(width)
    regs[key] = (regs[key] & ~(mask << offset)) | ((value & mask) << offset)


def _source(ins, index, regs, old, width):
    kind = ins.op_kind(index)
    if kind == ix.OpKind.MEMORY:
        if old is None:
            raise UnqualifiedBoundary("Missing memory input")
        return int.from_bytes(old, "little")
    if kind == ix.OpKind.REGISTER:
        return _read_register(regs, ins.op_register(index))
    if kind in _IMMEDIATES:
        return ins.immediate(index) & _mask(width)
    raise UnqualifiedBoundary("Unsupported scalar source")


def _width(ins, index, old):
    if ins.op_kind(index) == ix.OpKind.REGISTER:
        return _field(ins.op_register(index))[2]
    if ins.op_kind(index) == ix.OpKind.MEMORY and old is not None:
        return len(old)
    raise UnqualifiedBoundary("Expected a general register or memory")


def _product(op, ins, regs, old, result):
    """Predict the accumulator pair, or IMUL's truncated register result."""
    size = _width(ins, 0, old)
    low, high = {1: (ix.Register.AL, ix.Register.AH), 2: (ix.Register.AX, ix.Register.DX),
                 4: (ix.Register.EAX, ix.Register.EDX)}[size]
    implicit = ins.op_count == 1
    signed = op in ("IMUL", "IDIV")
    left = (_read_register(regs, low) if implicit
            else _source(ins, ins.op_count - 2, regs, old, size))
    right = _source(ins, ins.op_count - 1, regs, old, size)
    divide = op in ("DIV", "IDIV")
    bits = size * 8
    if divide:
        left |= _read_register(regs, high) << bits
    if signed:
        left = _signed(left, size * 2 if divide else size)
        right = _signed(right, size)
    if divide:
        if not right:
            raise UnqualifiedBoundary("Zero divisor would raise a divide error")
        # IDIV truncates toward zero. Python's signed // rounds down.
        quotient = abs(left) // abs(right)
        if (left < 0) != (right < 0):
            quotient = -quotient
        minimum = -(1 << (bits - 1)) if signed else 0
        maximum = (1 << (bits - int(signed))) - 1
        if not minimum <= quotient <= maximum:
            raise UnqualifiedBoundary("Quotient would raise a divide error")
        _put(result, low, quotient)
        _put(result, high, left - quotient * right)
        return 0x8d5
    value = left * right
    if implicit:
        _put(result, low, value)
        _put(result, high, value >> bits)
    else:
        _put(result, ins.op0_register, value)
    truncated = value & _mask(size)
    overflow = value != (_signed(truncated, size) if signed else truncated)
    result["eflags"] = (regs["eflags"] & ~0x801) | (0x801 if overflow else 0)
    return 0xd4


def _decimal_adjust(op, ins, regs, result):
    """Predict unprefixed decimal adjustments and mask only undefined flags."""
    conversion = op in ("AAM", "AAD")
    if ins.code_size != ix.CodeSize.CODE16 or ins.len != (2 if conversion else 1):
        raise UnqualifiedBoundary("Expected an unprefixed DOS decimal adjustment")
    ax = regs["eax"] & 0xffff
    al = ax & 0xff
    flags = regs["eflags"]
    if conversion:
        if ins.immediate8 != 10:
            raise UnqualifiedBoundary("Decimal conversion requires base ten")
        if op == "AAM":
            ah, al = divmod(al, 10)
        else:
            ah, al = 0, (10 * (ax >> 8) + al) & 0xff
        _put(result, ix.Register.AX, (ah << 8) | al)
        undefined = 0x811  # OF, AF, CF
    else:
        low = (al & 15) > 9 or bool(flags & 0x10)
        if op in ("AAA", "AAS"):
            if low:
                ax += 0x106 if op == "AAA" else -0x106
            _put(result, ix.Register.AX, ax & 0xff0f)
            result["eflags"] = (flags & ~0x11) | (0x11 if low else 0)
            return 0x8c4  # OF, SF, ZF, PF
        # Both tests use the original AL. DAS also reports a low-digit
        # borrow even when the high-digit correction is unnecessary.
        high = al > 0x99 or bool(flags & 1)
        carry = high or (op == "DAS" and low and al < 6)
        correction = (6 if low else 0) + (0x60 if high else 0)
        al = (al + (correction if op == "DAA" else -correction)) & 0xff
        _put(result, ix.Register.AL, al)
        flags = (flags & ~0x11) | (0x10 if low else 0) | int(carry)
        undefined = 0x800  # OF
    # AAM sets SF/ZF/PF from the remainder in AL, independent of AH.
    flags = (flags & ~0xc4) | (al & 0x80)
    if al == 0:
        flags |= 0x40
    if al.bit_count() % 2 == 0:
        flags |= 4
    result["eflags"] = flags
    return undefined


def scalar_result(ins, regs, old=None):
    """Return the full predicted registers, final memory bytes and undefined mask."""
    op = _NAMES.get(ins.mnemonic)
    result = dict(regs, eip=ins.next_ip16)
    if op is None:
        raise UnqualifiedBoundary("Unsupported scalar instruction for data access")
    if op in _DECIMAL:
        undefined = _decimal_adjust(op, ins, regs, result)
        return result, old, undefined
    if op == "NOP" and not ins.op_count:
        return result, old, 0
    if op == "XLATB":
        if old is None or len(old) != 1:
            raise UnqualifiedBoundary("Expected the original XLAT table byte")
        _put(result, ix.Register.AL, old[0])
        return result, old, 0
    if op in ("MUL", "IMUL", "DIV", "IDIV"):
        undefined = _product(op, ins, regs, old, result)
        return result, old, undefined
    if op in ("CBW", "CWD", "CWDE", "CDQ"):
        size = 1 if op == "CBW" else 4 if op == "CDQ" else 2
        signed = _signed(regs["eax"] & _mask(size), size)
        if op in ("CBW", "CWDE"):
            _put(result, ix.Register.AX if op == "CBW" else ix.Register.EAX, signed)
        else:
            _put(result, ix.Register.DX if op == "CWD" else ix.Register.EDX, -int(signed < 0))
        return result, old, 0
    if op == "LAHF":
        _put(result, ix.Register.AH, (regs["eflags"] & 0xd5) | 2)
        return result, old, 0
    if op == "SAHF":
        result["eflags"] = (regs["eflags"] & ~0xd5) | (regs["eax"] >> 8 & 0xd5)
        return result, old, 0

    size = _width(ins, 0, old)
    sign = 1 << (size * 8 - 1)
    undefined = 0
    if ins.mnemonic in _SETCC:
        value = int(condition_taken(_SETCC[ins.mnemonic], regs["eflags"]))
    elif op in ("MOV", "MOVSX", "MOVZX"):
        value = _source(ins, 1, regs, old, size)
        if op == "MOVSX":
            value = _signed(value, _width(ins, 1, old))
    else:
        dest = _source(ins, 0, regs, old, size)
        if op == "NOT":
            value = ~dest
        elif op == "XCHG":
            value = _source(ins, 1, regs, old, size)
            _put(result, ins.op1_register, dest)
        else:
            initial = regs["eflags"]
            if op in ("INC", "DEC", "NEG"):
                operation = "ADD" if op == "INC" else "SUB"
                a, b = (0, dest) if op == "NEG" else (dest, 1)
            else:
                operation = op
                a, b = dest, _source(ins, 1, regs, old, size)
            value, flags, undefined = _alu_result(operation, a, b, sign, initial, initial)
            if op in ("INC", "DEC"):
                flags = (flags & ~1) | (initial & 1)
            result["eflags"] = flags
    if op not in ("CMP", "TEST"):
        if ins.op0_kind == ix.OpKind.MEMORY:
            old = (value & _mask(size)).to_bytes(size, "little")
        else:
            _put(result, ins.op0_register, value)
    return result, old, undefined


def scalar_plan(session, ins, regs, raw, data=None):
    op = _NAMES.get(ins.mnemonic)
    if (not op or ins.flow_control != ix.FlowControl.NEXT or ins.has_lock_prefix
            or ins.has_rep_prefix or ins.has_repne_prefix or ins.code_size != ix.CodeSize.CODE16
            or op == "NOP" and ins.op_count):
        raise UnqualifiedBoundary("Unsupported scalar instruction for data access")
    memories = list(ix.InstructionInfoFactory().info(ins).used_memory())
    # Check the actual prefix bytes, including an FS or GS override
    # masked by another segment prefix during instruction decoding.
    n = 0
    while data and n < len(data) and data[n] in (0x26, 0x2e, 0x36, 0x3e, 0x64, 0x65, 0x66, 0x67):
        n += 1
    prefix = data[:n] if data else b""
    extended = ins.segment_prefix in (ix.Register.FS, ix.Register.GS)
    if (0x64 in prefix or 0x65 in prefix) and not extended:
        raise UnqualifiedBoundary("Conflicting scalar segment prefixes")
    if extended and (not memories or op == "XLATB"):
        raise UnqualifiedBoundary("Extended segments require an explicit memory operand")
    if not memories:
        expected, _, undefined = scalar_result(ins, regs)
        return [], expected, undefined
    if len(memories) != 1:
        raise UnqualifiedBoundary("Expected exactly one scalar data operand")
    if op == "XLATB" and ins.len != 1 + int(ins.has_segment_prefix):
        raise UnqualifiedBoundary("Unsupported XLAT prefix")
    if ins.op0_kind != ix.OpKind.MEMORY or op in ("CMP", "TEST", "MUL", "IMUL", "DIV", "IDIV", "XLATB"):
        modes = {ix.OpAccess.READ: "r"}
    elif op == "MOV" or ins.mnemonic in _SETCC:
        modes = {ix.OpAccess.WRITE: "w"}
    else:
        modes = {ix.OpAccess.READ_WRITE: "rw"}
    address32 = memories[0].address_size == ix.CodeSize.CODE32
    if address32 or extended:
        if not data or not any(ins.op_kind(i) == ix.OpKind.MEMORY for i in range(ins.op_count)):
            raise UnqualifiedBoundary("Expected an explicit scalar address")
        if (prefix.count(0x67) != int(address32) or prefix.count(0x66) > 1
                or n - prefix.count(0x66) - int(address32) > 1):
            raise UnqualifiedBoundary("Unsupported scalar address prefix")
    operand = _memory_operand(memories[0], modes, regs, raw, table=op == "XLATB", scalar32=address32,
                              displacement_size=ins.memory_displ_size)
    if address32:
        operand["address_bits"] = 32
    linear, size = operand["linear"], operand["length"]
    pc = regs["cs"] * 16 + regs["eip"]
    if "w" in operand["access"] and linear < pc + ins.len and pc < linear + size:
        raise UnqualifiedBoundary("Scalar store would modify its own instruction")
    old = bytes.fromhex(session.memory({"space": "linear", "offset": linear}, length=size)["hex"])
    if len(old) != size:
        raise UnqualifiedBoundary("Incomplete scalar memory operand")
    expected, new, undefined = scalar_result(ins, regs, old)
    operand.update(mnemonic=op, before_hex=old.hex(), after_hex=new.hex())
    if op in ("INC", "DEC"):
        operand.update(carry_preserved=True)
    return [operand], expected, undefined
