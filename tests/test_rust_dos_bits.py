"""Checked bit-string and scan accesses on an authored DOS bitmap."""
import os

import iced_x86 as ix
import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_access import _check_result, _instruction_plan
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from test_rust_dos_access import machine as machine


DATA = bytes.fromhex("00000080 0180 0200 01020080")
SETUP = bytes.fromhex(
    "bb8401 66b911000000 66baffffffff 66b800c03412 39c0"  # BX, ECX, EDX, EAX, CMP AX,AX
)
# Instruction stream to next stop, mnemonic, offset from DATA, result,
# selected bit, CF (None for scans), EAX.
EVENTS = [
    ("0fa30f",       "BT",  6, "0200",     1,  1,    0x1234c000),  # [BX],CX, next word
    ("0fab0f",       "BTS", 6, "0200",     1,  1,    0x1234c000),  # same-value set
    ("0fb30f",       "BTR", 6, "0000",     1,  1,    0x1234c000),
    ("0fb30f",       "BTR", 6, "0000",     1,  0,    0x1234c000),  # same-value reset
    ("0fbb0f",       "BTC", 6, "0200",     1,  0,    0x1234c000),
    ("0fbb17",       "BTC", 2, "0000",     15, 1,    0x1234c000),  # [BX],DX, preceding word
    ("0fba2700",     "BT",  4, "0180",     0,  1,    0x1234c000),
    ("260fba2f0f",   "BTS", 4, "0180",     15, 1,    0x1234c000),
    ("0fba3700",     "BTR", 4, "0080",     0,  1,    0x1234c000),
    ("0fba3f07",     "BTC", 4, "8080",     7,  0,    0x1234c000),
    ("0fbc07",       "BSF", 4, "8080",     7,  None, 0x12340007),
    ("0fbd07",       "BSR", 4, "8080",     15, None, 0x1234000f),
    ("b92100 660fab0f", "BTS", 8, "03020080", 1, 0,  0x1234000f),  # [BX],ECX, next dword
    ("660fbb17",     "BTC", 0, "00000080", 31, 0,    0x1234000f),
    ("660fba77041f", "BTR", 8, "03020000", 31, 1,    0x1234000f),
    ("660fbd4704",   "BSR", 8, "03020000", 9,  None, 9),
    ("660fbc4704",   "BSF", 8, "03020000", 0,  None, 0),
    # Register-only BTC EAX,EDX and BSF EAX,EAX must both complete before the next hit.
    ("660fbbd0 660fbcc0 0fa30f", "BT", 8, "0302", 1, 1, 31),
]


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires paired DOS debuggers")
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_bit_accesses(tmp_path, real_mode):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "BITS.COM"
    code = SETUP + b"".join(bytes.fromhex(row[0]) for row in EVENTS) + b"\xeb\xfe"
    path.write_bytes(code.ljust(0x80, b"\0") + DATA)
    with Project.create(tmp_path / "bits.fdb", path, image="com") as project:
        project.analyze()
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust,
                                  real_mode=real_mode and rust) as d:
                d.breakpoint("1000:0180", access="rw", length=len(DATA),
                             view="instruction" if rust else "static")
                if rust:
                    selected = d.breakpoint("1000:0187", access="w", view="instruction")
                    adjacent = d.breakpoint("1000:0185", access="r", view="instruction")
                ip = 0x100 + len(SETUP)
                memory = bytearray(DATA)
                for encoded, op, offset, new, bit, carry, eax in EVENTS:
                    ip += len(bytes.fromhex(encoded))
                    stop = d.run(timeout_ms=10000)
                    assert stop["outcome"] == "breakpoint"
                    regs = d.registers()
                    assert int(regs["instruction_pointer"], 16) == ip
                    assert int(regs["general"]["eax"], 16) == eax
                    flags = int(regs["eflags" if rust else "flags"], 16)
                    if carry is None:
                        assert flags & 0x40 == 0
                    else:
                        assert flags & 1 == carry
                    size = len(new) // 2
                    old = memory[offset:offset + size].hex()
                    memory[offset:offset + size] = bytes.fromhex(new)
                    assert d.memory("1000:0180", length=len(DATA))["hex"] == memory.hex()
                    if rust:
                        operand = stop["stop_reason"]["data_access"]
                        mode = "r" if op in ("BT", "BSF", "BSR") else "rw"
                        assert (operand["mnemonic"], operand["access"], operand["offset"], operand["length"],
                                operand["before_hex"], operand["after_hex"], operand["bit_index"]) == (
                                    op, mode, 0x180 + offset, size, old, new, bit)
                        ids = stop["stop_reason"]["breakpoint_ids"]
                        assert (selected["breakpoint_id"] in ids) == ("w" in mode and offset <= 7 < offset + size)
                        assert (adjacent["breakpoint_id"] in ids) == (offset <= 5 < offset + size)
                        assert operand["segment"] == ("es" if encoded.startswith("26") else "ds")
                        assert operand["undefined_eflags_mask"] == (0x895 if carry is None else 0x894)
                        assert operand["changed"] == (old != new)
                        assert operand["native_fetch"] and not operand["hardware_bus_observed"]


def _plan(code, *, session=None, **overrides):
    data = bytes.fromhex(code)
    regs = dict(eip=0x100, cs=0x1000, ds=0x1000, ebx=0x184, ecx=0, eax=0, eflags=0x242)
    regs.update(overrides)
    ds = dict(selector="1000", base="00010000", limit="0000FFFF", attr="0093")
    raw = dict(system=dict(mode="real", segments=dict(ds=ds)))
    ins = ix.Decoder(16, data, ip=regs["eip"]).decode()
    return _instruction_plan(session, ins, data, regs, raw)


@pytest.mark.parametrize("code,initial,index,result,flags,undefined", [
    ("0fa3c8", 0xaabb0001, 16, 0xaabb0001, 0x243, 0x894),  # BT AX,CX
    ("0fabc8", 0xaabb0001, -1, 0xaabb8001, 0x242, 0x894),
    ("0fbaf00f", 0xaabb8001, 0, 0xaabb0001, 0x243, 0x894),
    ("660fbbc8", 0x80000001, 63, 1, 0x243, 0x894),
    ("0fbcc0", 0xaabb8004, 0, 0xaabb0002, 0x202, 0x895),
    ("660fbdc0", 0xaabb8004, 0, 31, 0x202, 0x895),
])
def test_register_bit_selection_and_scan(code, initial, index, result, flags, undefined):
    operands, expected, mask = _plan(code, eax=initial, ecx=index & 0xffffffff)
    assert not operands and mask == undefined
    assert expected["eax"] == result and expected["eflags"] == flags
    assert expected["eip"] == 0x100 + len(bytes.fromhex(code))
    _check_result(expected, dict(expected, eflags=flags ^ mask), mask, [])
    for changed in (0x40, 0x200, 1 if mask == 0x894 else 0x400):
        with pytest.raises(UnqualifiedBoundary, match="register or flags"):
            _check_result(expected, dict(expected, eflags=flags ^ changed), mask, [])


@pytest.mark.parametrize("code", [
    "f00fab0f", "f20fa30f", "67670fa30f", "66660fb307", "262e0fbc07",
    "640fa30f", "260fa3c8", "0fba2710", "660fba3f20", "0fbcc0", "660fbdc0",
])
def test_reject_prefixes_excess_immediates_and_undefined_destinations(code):
    with pytest.raises(UnqualifiedBoundary):
        _plan(code)


@pytest.mark.parametrize("code,base,index", [
    ("0fa30f", 0, 0xffff), ("0fab0f", 0xfffe, 16),
    ("660fb30f", 0xfffd, 0), ("660fbb0f", 0, 0xffffffff),
    ("660fa30f", 0x180, 0x80000000), ("660fa30f", 0x180, 0x100000),
    ("0fab0f", 0xfe, 16), ("660fb30f", 0x104, 0xffffffff),
])
def test_bit_offset_wrap_or_self_store_refused_before_read(code, base, index):
    with pytest.raises(UnqualifiedBoundary, match="segment boundary|own instruction"):
        _plan(code, ebx=base, ecx=index)


@pytest.mark.parametrize("machine", [
    bytes.fromhex(code + " ebfe").ljust(0x84, b"\0")
    for code in ("0fbc068001", "660fbd068001", "0fba2e00010f", "0fba26ffff00")
], indirect=True)
def test_unsafe_bit_steps_leave_guest_unchanged(machine):
    machine.breakpoint("1000:0180", access="rw", length=4, view="instruction")
    before = machine.status()
    with pytest.raises(UnqualifiedBoundary):
        machine.run(timeout_ms=5000)
    after = machine.status()
    assert after["paused"] and machine.memory("1000:0180", length=4)["hex"] == "00000000"
    for field in ("icount", "state_seq", "stop_seq", "cs_ip"):
        assert before[field] == after[field]


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires paired DOS debuggers")
@pytest.mark.parametrize("layered", [False, True])
def test_write_only_point_skips_bt_and_catches_equal_bts(tmp_path, layered):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "MARK.COM"
    # Test, set and complement bit 15. Only the last instruction changes RAM.
    code = bytes.fromhex("0fba2680010f 0fba2e80010f 0fba3e80010f")
    base = b"\x90" * len(code) if layered else code
    path.write_bytes((base + b"\xeb\xfe").ljust(0x80, b"\0") + b"\0\x80")
    with Project.create(tmp_path / "mark.fdb", path, image="com") as project:
        project.analyze()
        if layered:
            layer = project.debug_layer("bit edits", kind="execute", patches=[
                dict(address="1000:0100", expected_hex=base.hex(), data_hex=code.hex())])["layer"]
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust) as d:
                if layered:
                    d.layers([layer])
                view = "layered" if layered else "instruction"
                d.breakpoint("1000:0181", access="w", view=view if rust else "static")
                for ip, value, changed in ((0x10c, "0080", False), (0x112, "0000", True)):
                    stop = d.run(timeout_ms=5000)
                    assert stop["outcome"] == "breakpoint"
                    assert int(d.registers()["instruction_pointer"], 16) == ip
                    assert d.memory("1000:0180", length=2)["hex"] == value
                    assert d.memory("1000:0100", length=len(code))["hex"] == base.hex()
                    if rust:
                        op = stop["stop_reason"]["data_access"]
                        assert op["changed"] is changed and op["access"] == "rw"
                        assert op["native_fetch"] == (not layered) and not op["hardware_bus_observed"]
                        if layered:
                            assert stop["native_steps"] == 0
                            assert stop["substitutions"][-1]["guest_ram_bytes_written"] == (2 if changed else 0)


def test_bit_scan_uses_original_address_and_checks_readback():
    class Bitmap:
        def memory(self, address, *, length):
            assert address == dict(space="linear", offset=0x10184) and length == 2
            return dict(hex="0400")

    # BSF BX,[BX] reads at the original BX before replacing the low half.
    operands, expected, undefined = _plan("0fbc1f", session=Bitmap(), ebx=0xabcd0184)
    assert expected["ebx"] == 0xabcd0002 and operands[0]["bit_index"] == 2
    with pytest.raises(UnqualifiedBoundary, match="memory readback"):
        _check_result(expected, expected, undefined, [(operands[0], b"\x05\0")])
