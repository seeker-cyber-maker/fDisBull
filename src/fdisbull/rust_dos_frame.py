"""Checked word-sized address calculations and stack frames."""

import iced_x86 as ix

from .rust_dos_access import _field
from .rust_dos_boundary import UnqualifiedBoundary
from .rust_dos_stack import check_stack_segment


def frame_plan(session, ins, data, regs, raw):
    """Predict unprefixed LEA, ENTER or LEAVE at an observed 16-bit DOS boundary."""
    if not isinstance(regs, dict):
        raise UnqualifiedBoundary("Missing frame register context")
    if ins.code_size != ix.CodeSize.CODE16 or len(data) != ins.len:
        raise UnqualifiedBoundary("Expected one complete 16-bit frame instruction")
    expected = dict(regs, eip=ins.next_ip16)
    if ins.code == ix.Code.LEA_R16_M and data.startswith(b"\x8d"):
        # No segment translation or memory read. Use the original inputs even
        # when the destination aliases one of the address registers.
        offset = ins.memory_displacement
        for reg in (ins.memory_base, ins.memory_index):
            if reg != ix.Register.NONE:
                offset += regs[_field(reg)[0]] & 0xffff
        name = _field(ins.op0_register)[0]
        expected[name] = (regs[name] & 0xffff0000) | (offset & 0xffff)
        return [], expected

    if ins.code == ix.Code.ENTERW_IMM16_IMM8 and data.startswith(b"\xc8"):
        return _enter(session, ins, regs, raw, expected)

    if ins.code != ix.Code.LEAVEW or data != b"\xc9":
        raise UnqualifiedBoundary("Unsupported or prefixed frame instruction")
    check_stack_segment(raw, regs["ss"])
    # LEAVE sets SP to BP before popping the saved frame pointer.
    bp = regs["ebp"] & 0xffff
    if bp + 2 > 0xffff:
        raise UnqualifiedBoundary("LEAVE stack pointer would wrap")
    linear = regs["ss"] * 16 + bp
    if linear < 0x500 or linear + 2 > 0xa0000:
        raise UnqualifiedBoundary("LEAVE stack operand outside conventional RAM")
    saved = bytes.fromhex(session.memory({"space": "linear", "offset": linear}, length=2)["hex"])
    if len(saved) != 2:
        raise UnqualifiedBoundary("Incomplete LEAVE stack operand")
    expected["esp"] = (regs["esp"] & 0xffff0000) | (bp + 2)
    expected["ebp"] = (regs["ebp"] & 0xffff0000) | int.from_bytes(saved, "little")
    operand = dict(mnemonic="LEAVE", segment="ss", offset=bp, linear=linear,
                   length=2, access="r", before_hex=saved.hex(), after_hex=saved.hex())
    return [operand], expected


def _enter(session, ins, regs, raw, expected):
    # Reject high-bit aliases rather than silently masking the nesting byte.
    level = ins.immediate8_2nd
    if level > 31:
        raise UnqualifiedBoundary("Unsupported ENTER nesting level")
    for key, limit in (("ss", 0xffff), ("esp", 0xffffffff), ("ebp", 0xffffffff)):
        if type(regs.get(key)) is not int or not 0 <= regs[key] <= limit:
            raise UnqualifiedBoundary("Missing or invalid ENTER stack register")
    check_stack_segment(raw, regs["ss"])
    bp = regs["ebp"] & 0xffff
    old_sp = regs["esp"] & 0xffff
    frame = old_sp - 2
    sp = frame - 2 * level - ins.immediate16
    if sp < 0:
        raise UnqualifiedBoundary("ENTER stack pointer would wrap")
    base = regs["ss"] * 16
    if base + sp < 0x500 or base + old_sp > 0xa0000:
        raise UnqualifiedBoundary("ENTER frame outside conventional RAM")
    if level > 1:
        # Restrict the whole source display to the caller's stack above
        # the new frame. A push must never change a later source word.
        first = bp - 2 * (level - 1)
        if first < 0:
            raise UnqualifiedBoundary("ENTER ancestor traversal would wrap")
        if base + first < 0x500 or base + bp > 0xa0000:
            raise UnqualifiedBoundary("ENTER ancestor outside conventional RAM")
        if first < old_sp:
            raise UnqualifiedBoundary("ENTER ancestors must lie above the new frame")
    expected["esp"] = (regs["esp"] & 0xffff0000) | sp
    expected["ebp"] = (regs["ebp"] & 0xffff0000) | frame

    if not callable(getattr(session, "memory", None)):
        raise UnqualifiedBoundary("Missing ENTER stack memory context")
    operands = []

    def word(offset, write=None):
        linear = base + offset
        sample = session.memory({"space": "linear", "offset": linear}, length=2)
        value = sample.get("hex") if isinstance(sample, dict) else None
        if not isinstance(value, str) or len(value) != 4 or any(c not in "0123456789abcdefABCDEF" for c in value):
            raise UnqualifiedBoundary("Incomplete or malformed ENTER stack operand")
        old = value.lower()
        operands.append(dict(mnemonic="ENTER", segment="ss", offset=offset, linear=linear,
                             length=2, access="r" if write is None else "w", before_hex=old,
                             after_hex=old if write is None else write))
        return old

    # Preserve the architectural read/push order. Local allocation moves
    # SP without writing the reserved bytes.
    word(frame, bp.to_bytes(2, "little").hex())
    for index in range(1, level):
        ancestor = word(bp - 2 * index)
        word(frame - 2 * index, ancestor)
    if level:
        word(frame - 2 * level, frame.to_bytes(2, "little").hex())
    return operands, expected
