"""Checked word-sized address calculations and stack-frame teardown."""

import iced_x86 as ix

from .rust_dos_access import _field
from .rust_dos_boundary import UnqualifiedBoundary
from .rust_dos_stack import check_stack_segment


def frame_plan(session, ins, data, regs, raw):
    """Predict unprefixed LEA or LEAVE at an observed 16-bit DOS boundary."""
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
