"""Data stops for integer conversions, exchanges, arithmetic and conditions."""
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from test_rust_dos_access import machine as machine


# One data instruction per row. Initialize AX, DX, and BX for comparable
# guest state across the two loaders. Only architecturally defined flags
# are compared between machines.
SETUP = "bb8001 6631c0 6631d2"
DATA = "80 7f feff 0300 0000 0000 0000"
EVENTS = [
    # instruction, mnemonic, offset, access, resulting bytes, EAX, EDX
    ("0fbe07",     "MOVSX",  0, "r",  "80",   0xff80, 0),
    ("660fb607",   "MOVZX",  0, "r",  "80",   0x80, 0),
    ("988a6701", "MOV",  1, "r",  "7f",   0x7f80, 0),
    ("8627",       "XCHG",   0, "rw", "7f",   0x8080, 0),
    ("866701",     "XCHG",   1, "rw", "80",   0x7f80, 0),
    ("f65f01",     "NEG",    1, "rw", "80",   0x7f80, 0),
    ("0f904706",   "SETO",   6, "w",  "01",   0x7f80, 0),
    ("f75702",     "NOT",    2, "rw", "0100", 0x7f80, 0),
    ("0f904706",   "SETO",   6, "w",  "01",   0x7f80, 0),
    ("f7d8660fbf4702", "MOVSX", 2, "r", "0100", 1, 0),
    ("b8feff 99 f76f04", "IMUL", 4, "r", "0300", 0xfffa, 0xffff),
    ("f77f04",     "IDIV",   4, "r",  "0300", 0xfffe, 0),
    ("6b4704fd",   "IMUL",   4, "r",  "0300", 0xfff7, 0),
    ("0faf4704",   "IMUL",   4, "r",  "0300", 0xffe5, 0),
    ("f76704",     "MUL",    4, "r",  "0300", 0xffaf, 2),
    ("f77704",     "DIV",    4, "r",  "0300", 0xffe5, 0),
    ("660fbf4704", "MOVSX",  4, "r",  "0300", 3, 0),
    ("66874708",   "XCHG",   8, "rw", "03000000", 0, 0),
]
PROGRAM = bytes.fromhex(SETUP + " ".join(e[0] for e in EVENTS) + " ebfe").ljust(128, b"\0") + bytes.fromhex(DATA)


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires paired DOS debuggers")
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_scalar_stops(tmp_path, real_mode):
    game = tmp_path / "game"
    game.mkdir()
    program = game / "INTEGER.COM"
    program.write_bytes(PROGRAM)
    with Project.create(tmp_path / "integer.fdb", program, image="com") as project:
        project.analyze()
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(exe, game, backend=backend, deterministic=rust,
                                  real_mode=rust and real_mode) as d:
                expected = bytearray.fromhex(DATA)
                d.breakpoint("1000:0180", length=len(expected), access="rw",
                             view="instruction" if rust else "static")
                ip = 0x100 + len(bytes.fromhex(SETUP))
                for code, name, offset, access, value, eax, edx in EVENTS:
                    ip += len(bytes.fromhex(code))
                    event = d.run(timeout_ms=8000)
                    assert event["outcome"] == "breakpoint", (name, backend)
                    regs = d.registers()
                    assert int(regs["instruction_pointer"], 16) == ip, (name, backend)
                    assert int(regs["general"]["eax"], 16) == eax, (name, backend)
                    assert int(regs["general"]["edx"], 16) == edx, (name, backend)
                    size = len(value) // 2
                    prior = expected[offset:offset + size].hex()
                    expected[offset:offset + size] = bytes.fromhex(value)
                    assert d.memory("1000:0180", length=len(expected))["hex"] == expected.hex()
                    if rust:
                        op, = event["stop_reason"]["data_accesses"]
                        assert (op["mnemonic"], op["offset"], op["access"]) == (name, 0x180 + offset, access)
                        assert (op["before_hex"], op["after_hex"], op["changed"]) == (prior, value, prior != value)
                        if name in ("IMUL", "MUL", "DIV", "IDIV"):
                            assert op["undefined_eflags_mask"] == (0x8d5 if "DIV" in name else 0xd4)


@pytest.mark.parametrize("machine", [
    bytes.fromhex("b80080 ba" + high + " " + op + " ebfe").ljust(64, b"\0") + bytes.fromhex(divisor)
    for high, op, divisor in [
        ("0000", "f7364001", "0000"),  # unsigned zero
        ("0100", "f7364001", "0100"),  # quotient overflow
        ("ffff", "f73e4001", "ffff"),  # -32768 / -1
        ("0000", "f63e4001", "ff00"),  # signed byte quotient overflow
    ]
], indirect=True)
def test_divide_error_is_refused_without_running(machine):
    machine.step(2)
    machine.breakpoint("1000:0140", access="r", length=2)
    before = machine.status()
    with pytest.raises(UnqualifiedBoundary, match="divis|[Qq]uotient"):
        machine.run()
    after = machine.status()
    for field in ("state_seq", "icount", "cs_ip", "stop_seq"):
        assert after[field] == before[field]
