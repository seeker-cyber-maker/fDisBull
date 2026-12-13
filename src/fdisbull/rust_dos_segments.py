"""Checked 16-bit segment transfers at an unpaged real or V86 boundary."""

import iced_x86 as ix

from .rust_dos_access import _NAMES, _field, _memory_operand, _segment
from .rust_dos_boundary import UnqualifiedBoundary
from .rust_dos_stack import _stack_operand
from .rust_dos_trace import _native_hex


_FORMS = {
    ix.Code.PUSHW_ES: (0x06, "PUSH"), ix.Code.PUSHW_CS: (0x0e, "PUSH"),
    ix.Code.PUSHW_SS: (0x16, "PUSH"), ix.Code.PUSHW_DS: (0x1e, "PUSH"),
    ix.Code.POPW_ES: (0x07, "POP"), ix.Code.POPW_DS: (0x1f, "POP"),
    ix.Code.PUSHW_FS: (0x0f, "PUSH"), ix.Code.PUSHW_GS: (0x0f, "PUSH"),
    ix.Code.POPW_FS: (0x0f, "POP"), ix.Code.POPW_GS: (0x0f, "POP"),
    ix.Code.MOV_RM16_SREG: (0x8c, "MOV"), ix.Code.MOV_SREG_RM16: (0x8e, "MOV"),
    ix.Code.LES_R16_M1616: (0xc4, "LES"), ix.Code.LDS_R16_M1616: (0xc5, "LDS"),
    ix.Code.LFS_R16_M1616: (0x0f, "LFS"), ix.Code.LGS_R16_M1616: (0x0f, "LGS"),
}


_POINTER_LOADS = {ix.Mnemonic.LES: "es", ix.Mnemonic.LDS: "ds",
                  ix.Mnemonic.LFS: "fs", ix.Mnemonic.LGS: "gs"}


def _segment_name(ins):
    if ins.mnemonic in _POINTER_LOADS:
        return _POINTER_LOADS[ins.mnemonic]
    return _NAMES[ins.op1_register if ins.code == ix.Code.MOV_RM16_SREG else ins.op0_register]


def _check_cache(raw, name, selector):
    try:
        _segment(raw, name, selector)
        system = raw["system"]
        cache = system["segments"][name]
        attr = _native_hex(cache, "attr", 4)
        value = _native_hex(cache, "selector", 4)
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise UnqualifiedBoundary(f"Unverified DOS {name} segment cache") from exc
    if value != selector or attr != {"real": 0x93, "v86": 0xf3}.get(system.get("mode")):
        raise UnqualifiedBoundary(f"Unexpected DOS {name} segment cache")


def check_loaded_segments(ins, before_regs, after_regs, actual_raw):
    """Check even same-selector loads, which can still reload a hidden cache."""
    if ins.code not in _FORMS:
        return
    name = _segment_name(ins)
    if ins.mnemonic == ix.Mnemonic.PUSH or ins.code == ix.Code.MOV_RM16_SREG:
        if after_regs[name] != before_regs[name]:
            raise UnqualifiedBoundary("Segment source register changed")
    _check_cache(actual_raw, name, after_regs[name])


def _explicit_operand(session, ins, regs, raw, mnemonic, store):
    memories = list(ix.InstructionInfoFactory().info(ins).used_memory())
    if len(memories) != 1:
        raise UnqualifiedBoundary("Expected one segment transfer operand")
    modes = {ix.OpAccess.WRITE: "w"} if store else {ix.OpAccess.READ: "r"}
    operand = _memory_operand(memories[0], modes, regs, raw)
    name = operand["segment"]
    _check_cache(raw, name, regs[name])
    size = 2 if mnemonic == "MOV" else 4
    if operand["length"] != size:
        raise UnqualifiedBoundary("Unexpected segment transfer width")
    location = dict(space="linear", offset=operand["linear"])
    old = bytes.fromhex(session.memory(location, length=size)["hex"])
    if len(old) != size:
        raise UnqualifiedBoundary("Incomplete segment transfer operand")
    operand.update(mnemonic=mnemonic, before_hex=old.hex(), after_hex=old.hex())
    return operand, old


def _store_selector(operand, value, ins, regs):
    pc = regs["cs"] * 16 + regs["eip"]
    if operand["linear"] < pc + ins.len and pc < operand["linear"] + operand["length"]:
        raise UnqualifiedBoundary("Segment store would overwrite its own instruction")
    operand["after_hex"] = value.to_bytes(2, "little").hex()


def segment_plan(session, ins, data, regs, raw):
    """Resolve the source before replacing an index or segment register."""
    form = _FORMS.get(ins.code)
    if form is None:
        if (ins.mnemonic in _POINTER_LOADS or ins.mnemonic == ix.Mnemonic.LSS
                or ins.mnemonic in (ix.Mnemonic.MOV, ix.Mnemonic.PUSH, ix.Mnemonic.POP)
                and any(ix.RegisterExt.is_segment_register(ins.op_register(i))
                        for i in range(ins.op_count))):
            raise UnqualifiedBoundary("Unsupported segment transfer")
        return None
    opcode, mnemonic = form
    if len(data) != ins.len or data[0] != opcode:
        raise UnqualifiedBoundary("Prefixed or truncated segment transfer")
    name = _segment_name(ins)
    store = ins.code == ix.Code.MOV_RM16_SREG
    allowed = ("cs", "ss", "ds", "es", "fs", "gs") if store or mnemonic == "PUSH" else ("ds", "es", "fs", "gs")
    if name not in allowed or name not in regs:
        raise UnqualifiedBoundary("Unsupported segment register")
    _check_cache(raw, name, regs[name])
    if mnemonic in ("PUSH", "POP"):
        operand, expected, old = _stack_operand(session, ins, mnemonic, regs, raw)
        if mnemonic == "POP":
            expected[name] = int.from_bytes(old, "little")
            operand["after_hex"] = old.hex()
        else:
            _store_selector(operand, regs[name], ins, regs)
        return [operand], expected

    expected = dict(regs, eip=ins.next_ip16)
    rm = 0 if store else 1
    if ins.op_kind(rm) == ix.OpKind.REGISTER:
        key, _, _ = _field(ins.op_register(rm))
        if store:
            expected[key] = (regs[key] & 0xffff0000) | regs[name]
        else:
            expected[name] = regs[key] & 0xffff
        return [], expected

    operand, old = _explicit_operand(session, ins, regs, raw, mnemonic, store)
    if store:
        _store_selector(operand, regs[name], ins, regs)
    else:
        expected[name] = int.from_bytes(old[-2:], "little")
        if ins.mnemonic in _POINTER_LOADS:
            key, _, _ = _field(ins.op0_register)
            expected[key] = (regs[key] & 0xffff0000) | int.from_bytes(old[:2], "little")
    return [operand], expected
