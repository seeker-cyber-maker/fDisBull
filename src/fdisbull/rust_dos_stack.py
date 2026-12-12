"""Predict single-word implicit stack accesses at a checked DOS boundary."""

import iced_x86 as ix

from .rust_dos_access import _field, _segment
from .rust_dos_boundary import UnqualifiedBoundary
from .rust_dos_trace import _native_hex


# Exact lengths exclude redundant prefixes as well as size and segment overrides.
_FORMS = {
    ix.Code.PUSH_R16: ("PUSH", 1),
    ix.Code.PUSH_IMM16: ("PUSH", 3),
    ix.Code.PUSHW_IMM8: ("PUSH", 2),
    ix.Code.POP_R16: ("POP", 1),
    ix.Code.CALL_REL16: ("CALL", 3),
    ix.Code.RETNW: ("RET", 1),
    ix.Code.RETNW_IMM16: ("RET", 3),
}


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


def stack_plan(session, ins, data, regs, raw):
    """Derive the operand and complete expected register file before dispatch."""
    if ins.mnemonic not in (ix.Mnemonic.PUSH, ix.Mnemonic.POP, ix.Mnemonic.CALL,
                            ix.Mnemonic.RET, ix.Mnemonic.RETF):
        return None
    form = _FORMS.get(ins.code)
    if not form or len(data) != form[1] or ins.len != form[1]:
        raise UnqualifiedBoundary("Unsupported or prefixed stack instruction")
    mnemonic = form[0]
    if ins.code in (ix.Code.PUSH_R16, ix.Code.POP_R16):
        name, _, _ = _field(ins.op0_register)
        if name == "esp":
            raise UnqualifiedBoundary("Stack pointer aliases the explicit operand")

    check_stack_segment(raw, regs["ss"])
    sp = regs["esp"] & 0xffff
    next_sp = sp + ins.stack_pointer_increment
    if not 0 <= next_sp <= 0xffff:
        raise UnqualifiedBoundary("Stack pointer would wrap")
    write = mnemonic in ("CALL", "PUSH")
    offset = next_sp if write else sp
    linear = regs["ss"] * 16 + offset
    if linear < 0x500 or linear + 2 > 0xa0000:
        raise UnqualifiedBoundary("Stack word outside conventional RAM")
    old = bytes.fromhex(session.memory({"space": "linear", "offset": linear}, length=2)["hex"])
    if len(old) != 2:
        raise UnqualifiedBoundary("Incomplete stack word")
    word = int.from_bytes(old, "little")
    expected = dict(regs, eip=ins.next_ip16, esp=(regs["esp"] & 0xffff0000) | next_sp)
    if mnemonic == "CALL":
        word = ins.next_ip16
        expected["eip"] = ins.near_branch16
    elif mnemonic == "RET":
        expected["eip"] = word
    elif mnemonic == "POP":
        expected[name] = (regs[name] & 0xffff0000) | word
    elif ins.code == ix.Code.PUSH_R16:
        word = regs[name] & 0xffff
    else:
        word = ins.immediate(0) & 0xffff
    operand = dict(mnemonic=mnemonic, segment="ss", offset=offset, linear=linear,
                   length=2, access="w" if write else "r", before_hex=old.hex(),
                   after_hex=word.to_bytes(2, "little").hex())
    return operand, expected
