"""Predict word and dword operands on a checked 16-bit DOS stack."""

import iced_x86 as ix

from .rust_dos_access import _field, _memory_operand, _segment
from .rust_dos_boundary import UnqualifiedBoundary
from .rust_dos_trace import _native_hex


# Exact lengths exclude redundant prefixes as well as size and segment overrides.
_FORMS = {
    ix.Code.PUSHFW: ("PUSHF", 1),
    ix.Code.PUSHAW: ("PUSHA", 1),
    ix.Code.POPAW: ("POPA", 1),
    ix.Code.PUSH_R16: ("PUSH", 1),
    ix.Code.PUSH_IMM16: ("PUSH", 3),
    ix.Code.PUSHW_IMM8: ("PUSH", 2),
    ix.Code.POP_R16: ("POP", 1),
    ix.Code.CALL_REL16: ("CALL", 3),
    ix.Code.RETNW: ("RET", 1),
    ix.Code.RETNW_IMM16: ("RET", 3),
}


# A single 66h override changes operand width while SS still uses SP.
_DWORD_FORMS = {
    ix.Code.PUSHAD: ("PUSHAD", 2),
    ix.Code.POPAD: ("POPAD", 2),
    ix.Code.PUSH_R32: ("PUSH", 2),
    ix.Code.POP_R32: ("POP", 2),
    ix.Code.PUSH_RM32: ("PUSH", 3),  # register only
    ix.Code.POP_RM32: ("POP", 3),
    ix.Code.PUSHD_IMM32: ("PUSH", 6),
    ix.Code.PUSHD_IMM8: ("PUSH", 3),
}


# Ascending addresses in the PUSHA(D) frame. Save the original SP or ESP.
_FRAME = ("edi", "esi", "ebp", "esp", "ebx", "edx", "ecx", "eax")


def check_stack_segment(raw, ss):
    """Require Rust-DOS's ordinary writable, 16-bit real or V86 data cache."""
    try:
        _segment(raw, "ss", ss)
        system = raw["system"]
        cache = system["segments"]["ss"]
        attr = _native_hex(cache, "attr", 4)
        selector = _native_hex(cache, "selector", 4)
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise UnqualifiedBoundary("Unverified DOS stack segment") from exc
    if selector != ss or attr != {"real": 0x93, "v86": 0xf3}.get(system.get("mode")):
        raise UnqualifiedBoundary("Expected an ordinary 16-bit DOS stack segment")


def _stack_operand(session, ins, mnemonic, regs, raw, *, width=2):
    check_stack_segment(raw, regs["ss"])
    sp = regs["esp"] & 0xffff
    next_sp = sp + ins.stack_pointer_increment
    if not 0 <= next_sp <= 0xffff:
        raise UnqualifiedBoundary("Stack pointer would wrap")
    if mnemonic == "PUSHF" and raw["system"]["mode"] == "v86" and regs["eflags"] & 0x3000 != 0x3000:
        raise UnqualifiedBoundary("V86 PUSHF requires IOPL 3")
    write = mnemonic in ("CALL", "PUSH", "PUSHA", "PUSHAD", "PUSHF")
    offset = next_sp if write else sp
    linear = regs["ss"] * 16 + offset
    length = width * 8 if mnemonic in ("PUSHA", "POPA", "PUSHAD", "POPAD") else width
    if offset + length > 0x10000 or linear < 0x500 or linear + length > 0xa0000:
        raise UnqualifiedBoundary("Stack operand outside DOS segment or conventional RAM")
    if width == 4 and write:
        pc = regs["cs"] * 16 + regs["eip"]
        if linear < pc + ins.len and pc < linear + length:
            raise UnqualifiedBoundary("Dword stack store would modify its own instruction")
    old = bytes.fromhex(session.memory({"space": "linear", "offset": linear}, length=length)["hex"])
    if len(old) != length:
        raise UnqualifiedBoundary("Incomplete stack operand")
    expected = dict(regs, eip=ins.next_ip16, esp=(regs["esp"] & 0xffff0000) | next_sp)
    operand = dict(mnemonic=mnemonic, segment="ss", offset=offset, linear=linear,
                   length=length, access="w" if write else "r", before_hex=old.hex())
    return operand, expected, old


def stack_plan(session, ins, data, regs, raw, *, dword=False):
    """Derive the operand and complete expected register file before dispatch."""
    if ins.mnemonic not in (ix.Mnemonic.PUSH, ix.Mnemonic.POP, ix.Mnemonic.CALL,
                            ix.Mnemonic.RET, ix.Mnemonic.RETF, ix.Mnemonic.PUSHF,
                            ix.Mnemonic.PUSHA, ix.Mnemonic.POPA, ix.Mnemonic.PUSHAD, ix.Mnemonic.POPAD):
        return None
    form = (_DWORD_FORMS if dword else _FORMS).get(ins.code)
    if (not form or len(data) != form[1] or ins.len != form[1]
            or dword and (data[0] != 0x66 or ins.code_size != ix.CodeSize.CODE16
                          or ins.op0_kind == ix.OpKind.MEMORY)):
        raise UnqualifiedBoundary("Unsupported or prefixed stack instruction")
    mnemonic = form[0]
    width = 4 if dword else 2
    mask = (1 << (width * 8)) - 1
    register = mnemonic in ("PUSH", "POP") and ins.op0_kind == ix.OpKind.REGISTER
    if register:
        name, _, _ = _field(ins.op0_register)
        if name == "esp":
            raise UnqualifiedBoundary("Stack pointer aliases the explicit operand")

    operand, expected, old = _stack_operand(session, ins, mnemonic, regs, raw, width=width)
    offset, linear = operand["offset"], operand["linear"]
    if mnemonic in ("PUSHA", "PUSHAD"):
        operand["after_hex"] = b"".join((regs[key] & mask).to_bytes(width, "little")
                                         for key in _FRAME).hex()
        return operand, expected
    if mnemonic in ("POPA", "POPAD"):
        # Exclude the discarded SP/ESP from both input values and point matching.
        spans = []
        for start, end in ((0, 3 * width), (4 * width, 8 * width)):
            for index in range(start, end, width):
                key = _FRAME[index // width]
                value = int.from_bytes(old[index:index + width], "little")
                expected[key] = (regs[key] & ~mask) | value
            data_hex = old[start:end].hex()
            spans.append(dict(operand, offset=offset + start, linear=linear + start,
                              length=end - start, before_hex=data_hex, after_hex=data_hex))
        return spans, expected
    value = int.from_bytes(old, "little")
    if mnemonic == "CALL":
        value = ins.next_ip16
        expected["eip"] = ins.near_branch16
    elif mnemonic == "RET":
        expected["eip"] = value
    elif mnemonic == "POP":
        expected[name] = (regs[name] & ~mask) | value
    elif mnemonic == "PUSHF":
        value = regs["eflags"] & mask
    elif register:
        value = regs[name] & mask
    else:
        value = ins.immediate(0) & mask
    operand["after_hex"] = value.to_bytes(width, "little").hex()
    return operand, expected


_WORD_TRANSFERS = {
    ix.Code.CALL_RM16: "CALL", ix.Code.JMP_RM16: "JMP",
    ix.Code.PUSH_RM16: "PUSH", ix.Code.POP_RM16: "POP",
}


def word_transfer_plan(session, ins, data, regs, raw):
    """Resolve the explicit r/m16 operand separately from any stack access."""
    mnemonic = _WORD_TRANSFERS.get(ins.code)
    if not mnemonic or data[0] not in (0xff, 0x8f) or len(data) != ins.len:
        raise UnqualifiedBoundary("Unsupported or prefixed word transfer")
    pop = mnemonic == "POP"
    explicit = None
    if ins.op0_kind == ix.OpKind.REGISTER:
        name, _, width = _field(ins.op0_register)
        if name == "esp" or width != 2:
            raise UnqualifiedBoundary("Unsupported word transfer register")
        value = regs[name] & 0xffff
    elif ins.op0_kind == ix.OpKind.MEMORY:
        # Iced lists the explicit operand before the implicit stack slot,
        # including for POP where the CPU consumes the stack word first.
        memories = list(ix.InstructionInfoFactory().info(ins).used_memory())
        modes = {ix.OpAccess.WRITE: "w"} if pop else {ix.OpAccess.READ: "r"}
        if len(memories) != (1 if mnemonic == "JMP" else 2):
            raise UnqualifiedBoundary("Unexpected word transfer operands")
        explicit = _memory_operand(memories[0], modes, regs, raw)
        if explicit["length"] != 2:
            raise UnqualifiedBoundary("Expected a word operand")
        if explicit["segment"] == "ss":
            check_stack_segment(raw, regs["ss"])
        location = {"space": "linear", "offset": explicit["linear"]}
        old = bytes.fromhex(session.memory(location, length=2)["hex"])
        if len(old) != 2:
            raise UnqualifiedBoundary("Incomplete word transfer operand")
        explicit.update(mnemonic=mnemonic, before_hex=old.hex(), after_hex=old.hex())
        value = int.from_bytes(old, "little")
    else:
        raise UnqualifiedBoundary("Unsupported word transfer operand")

    operands = [explicit] if explicit else []
    if mnemonic == "JMP":
        return operands, dict(regs, eip=value)
    stack, expected, old = _stack_operand(session, ins, mnemonic, regs, raw)
    if explicit and abs(explicit["linear"] - stack["linear"]) < 2:
        raise UnqualifiedBoundary("Overlapping stack and explicit word operands")
    if pop:
        stack["after_hex"] = old.hex()
        if explicit:
            explicit["after_hex"] = old.hex()
        else:
            expected[name] = (regs[name] & 0xffff0000) | int.from_bytes(old, "little")
        return [stack, *operands], expected
    if mnemonic == "CALL":
        expected["eip"] = value
        value = ins.next_ip16
    stack["after_hex"] = value.to_bytes(2, "little").hex()
    return [*operands, stack], expected
