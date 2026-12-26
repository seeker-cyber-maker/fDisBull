"""Checked scalar shift and rotate stops on an authored COM."""
import os

import iced_x86 as ix
import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_shifts import _shift_result, shift_plan
from test_rust_dos_access import machine as machine


# Instruction, name, byte offset, resulting operand, undefined flags, defined
# CF/OF bits. BX points at DATA. Full-width ROL/ROR still touch the operand.
DATA = bytes.fromhex("81 0180 01000080 81 80 01 81")
EVENTS = [
    ("c0 07 08", "ROL", 0, "81", 0x800, 1),
    ("c0 0f 08", "ROR", 0, "81", 0x800, 1),
    ("d0 27", "SHL", 0, "02", 0x10, 0x801),
    ("d3 6f 01", "SHR", 1, "0040", 0x10, 0x801),
    ("66 c1 7f 03 02", "SAR", 3, "000000e0", 0x810, 0),
    ("c0 47 07 21", "ROL", 7, "03", 0, 0x801),
    ("d2 57 08", "RCL", 8, "01", 0, 0x801),
    ("d0 5f 09", "RCR", 9, "80", 0, 0x801),
    ("26 d0 4f 0a", "ROR", 10, "c0", 0, 1),
    ("c0 27 08", "SHL", 0, "00", 0x811, 0),
]
SETUP = bytes.fromhex(
    "bb8001 66b880813412 b101 d0c4 d2d8 66d1d0 "  # ROL AH, RCR AL, RCL EAX
    "39c0 b100 c02700 c02720 d227 c00700 c00f20 c01709 c01f09 b101"
)


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires paired DOS debuggers")
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_shift_stops(tmp_path, real_mode):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "SHIFTS.COM"
    code = SETUP + b"".join(bytes.fromhex(row[0]) for row in EVENTS) + b"\xeb\xfe"
    path.write_bytes(code.ljust(0x80, b"\0") + DATA)
    with Project.create(tmp_path / "paired.fdb", path, image="com") as project:
        project.analyze()
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust,
                                  real_mode=real_mode and rust) as d:
                d.breakpoint("1000:0180", access="r" if real_mode else "w", length=len(DATA),
                             view="instruction" if rust else "static")
                ip = 0x100 + len(SETUP)
                memory = bytearray(DATA)
                status_flags = 0x44  # CMP AX,AX sets ZF and PF before the zero counts
                for encoded, op, offset, new, undefined, carry_overflow in EVENTS:
                    ip += len(bytes.fromhex(encoded))
                    stop = d.run(timeout_ms=10000)
                    assert stop["outcome"] == "breakpoint"
                    regs = d.registers()
                    assert int(regs["instruction_pointer"], 16) == ip
                    assert int(regs["general"]["eax"], 16) == 0x24680780
                    flags = int(regs["eflags" if rust else "flags"], 16)
                    assert flags & (0x801 & ~undefined) == carry_overflow
                    if op in ("SHL", "SHR", "SAR"):
                        status_flags = {"02": 0, "0040": 4, "000000e0": 0x84, "00": 0x44}[new]
                    assert flags & 0xc4 == status_flags
                    size = len(new) // 2
                    old = memory[offset:offset + size].hex()
                    memory[offset:offset + size] = bytes.fromhex(new)
                    assert d.memory("1000:0180", length=len(DATA))["hex"] == memory.hex()
                    if rust:
                        item = stop["stop_reason"]["data_access"]
                        assert (item["mnemonic"], item["access"], item["offset"], item["length"],
                                item["before_hex"], item["after_hex"]) == (
                                    op, "rw", 0x180 + offset, size, old, new)
                        assert item["undefined_eflags_mask"] == undefined
                        assert item["eflags_after"] == flags
                        assert item["changed"] == (old != new)
                        assert not item["hardware_bus_observed"]


@pytest.mark.parametrize("op", ["SHL", "SHR", "SAR", "ROL", "ROR", "RCL", "RCR"])
def test_masked_zero_preserves_every_flag(op):
    assert _shift_result(op, 0x81, 8, 0xe0, 0xad7) == (0x81, 0xad7, 0, False)


@pytest.mark.parametrize("op,width,source,count,initial,result,defined,undefined", [
    ("SHL", 8, 0x80, 1, 0, 0, 0x845, 0x10),
    ("SHR", 16, 0x8001, 33, 0, 0x4000, 0x805, 0x10),
    ("SHR", 8, 0xff, 8, 0, 0, 0x44, 0x811),
    ("SAR", 8, 0x80, 31, 0, 0xff, 0x85, 0x810),
    ("SAR", 32, 0x80000001, 1, 0x800, 0xc0000000, 0x85, 0x10),
    ("ROL", 16, 0x8000, 16, 0xd5, 0x8000, 0xd4, 0x800),
    ("ROR", 8, 0x01, 1, 0xd4, 0x80, 0x8d5, 0),
    ("RCL", 8, 0x80, 10, 1, 1, 1, 0x800),
    ("RCR", 16, 0x8000, 18, 1, 0xc000, 0, 0x800),
    ("RCR", 32, 2, 1, 1, 0x80000001, 0x800, 0),
])
def test_flag_edges(op, width, source, count, initial, result, defined, undefined):
    value, flags, ignored, visit = _shift_result(op, source, width, count, initial | 0x202)
    assert visit and value == result and ignored == undefined
    assert flags & ~ignored == defined | 0x202


def test_cl_destination_uses_original_count():
    data = bytes.fromhex("d2e1")
    regs = dict(ecx=0x1234ab03, eflags=0x202)
    plan = shift_plan(None, ix.Decoder(16, data, ip=0x100).decode(), data, regs, {})
    assert plan == ([], dict(ecx=0x1234ab18, eflags=0x206, eip=0x102), 0x810)


@pytest.mark.parametrize("encoded", ["f3d027", "6767d127", "6666d127", "26d1e0", "66d027"])
def test_rejects_unqualified_prefixes(encoded):
    data = bytes.fromhex(encoded)
    with pytest.raises(UnqualifiedBoundary):
        shift_plan(None, ix.Decoder(16, data).decode(), data, {}, {})


@pytest.mark.parametrize("machine", [bytes.fromhex(code + " ebfe") for code in (
    "d126ffff", "64d0268001", "c126ffff00",
)], indirect=True)
def test_invalid_address_refused_before_dispatch(machine):
    machine.breakpoint("1000:0100", access="rw", view="instruction")
    before = machine.status()
    with pytest.raises(UnqualifiedBoundary):
        machine.run(timeout_ms=5000)
    assert machine.status()["icount"] == before["icount"]
    assert int(machine.registers()["ip"], 16) == 0x100
