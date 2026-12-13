"""Checked 16:16 CALL, JMP and RETF in ordinary DOS real and V86 mode."""

import iced_x86 as ix

from .rust_dos_access import _field, _memory_operand
from .rust_dos_boundary import UnqualifiedBoundary
from .rust_dos_stack import check_stack_segment
from .rust_dos_segments import _check_cache


_FORMS = {
    ix.Code.CALL_PTR1616: ("CALL", 0x9a),
    ix.Code.JMP_PTR1616: ("JMP", 0xea),
    ix.Code.CALL_M1616: ("CALL", 0xff),
    ix.Code.JMP_M1616: ("JMP", 0xff),
    ix.Code.RETFW: ("RETF", 0xcb),
    ix.Code.RETFW_IMM16: ("RETF", 0xca),
}


def _read(session, operand, mnemonic):
    address = {"space": "linear", "offset": operand["linear"]}
    data = bytes.fromhex(session.memory(address, length=operand["length"])["hex"])
    if len(data) != operand["length"]:
        raise UnqualifiedBoundary("Incomplete far transfer operand")
    operand.update(mnemonic=mnemonic, before_hex=data.hex(), after_hex=data.hex())
    return data


def _pointer(ins, regs, raw):
    memory = next(iter(ix.InstructionInfoFactory().info(ins).used_memory()))
    operand = _memory_operand(memory, {ix.OpAccess.READ: "r"}, regs, raw)
    if operand["length"] != 4 or operand["segment"] not in ("ds", "ss"):
        raise UnqualifiedBoundary("Expected an ordinary DOS 16:16 pointer")
    _check_cache(raw, operand["segment"], regs[operand["segment"]])
    # _memory_operand resolves modulo 64 KiB. Reject address arithmetic that
    # needs this wrap, interpreting disp8 as a sign-extended displacement.
    offset = memory.displacement
    if ins.memory_displ_size == 1 and offset >= 0x8000:
        offset -= 0x10000
    for reg in (memory.base, memory.index):
        if reg != ix.Register.NONE:
            offset += regs[_field(reg)[0]] & 0xffff
    if offset != operand["offset"]:
        raise UnqualifiedBoundary("Far pointer address would wrap")
    return operand


def far_plan(session, ins, data, regs, raw):
    """Return ordered architectural operands and the complete post-transfer CPU."""
    form = _FORMS.get(ins.code)
    if form is None:
        return None
    mnemonic, opcode = form
    if len(data) != ins.len or data[0] != opcode or regs["eip"] + ins.len > 0xffff:
        raise UnqualifiedBoundary("Prefixed, incomplete or wrapping far transfer")
    expected = dict(regs)
    operands = []
    call = mnemonic == "CALL"
    if mnemonic != "JMP":
        check_stack_segment(raw, regs["ss"])
        sp = regs["esp"] & 0xffff
        next_sp = sp + ins.stack_pointer_increment
        if not 0 <= next_sp <= 0xffff:
            raise UnqualifiedBoundary("Far transfer stack pointer would wrap")
        expected["esp"] = (regs["esp"] & 0xffff0000) | next_sp
        offset = next_sp if call else sp
        frame = regs["ss"] * 16 + offset
        if frame < 0x500 or frame + 4 > 0xa0000:
            raise UnqualifiedBoundary("Far transfer stack outside conventional RAM")
        fetch = regs["cs"] * 16 + regs["eip"]
        if frame < fetch + ins.len and fetch < frame + 4:
            raise UnqualifiedBoundary("Far transfer stack overlaps instruction")
    if opcode == 0xff:
        pointer = _pointer(ins, regs, raw)
        if call and abs(pointer["linear"] - frame) < 4:
            raise UnqualifiedBoundary("Far pointer overlaps return frame")
        value = _read(session, pointer, mnemonic)
        operands.append(pointer)
        expected.update(eip=int.from_bytes(value[:2], "little"), cs=int.from_bytes(value[2:], "little"))
    elif mnemonic != "RETF":
        expected.update(cs=ins.far_branch_selector, eip=ins.far_branch16)

    if mnemonic != "JMP":
        # CALL pushes CS then the return IP. RETF pops IP then CS. Its
        # optional argument area is discarded without reading any bytes.
        for delta, name in ([(2, "cs"), (0, "eip")] if call else [(0, "eip"), (2, "cs")]):
            word = dict(segment="ss", offset=offset + delta, linear=frame + delta,
                        length=2, access="w" if call else "r")
            old = _read(session, word, mnemonic)
            if call:
                value = regs["cs"] if name == "cs" else ins.next_ip16
                word["after_hex"] = value.to_bytes(2, "little").hex()
            else:
                expected[name] = int.from_bytes(old, "little")
            operands.append(word)

    target = expected["cs"] * 16 + expected["eip"]
    if not session.runtime_base <= target < session.runtime_base + session.module_size:
        raise UnqualifiedBoundary("Far transfer would leave the mapped DOS image")
    if call and (frame <= target < frame + 4 or frame <= fetch + ins.len < frame + 4):
        raise UnqualifiedBoundary("Far transfer stack aliases destination or return address")
    return operands, expected
