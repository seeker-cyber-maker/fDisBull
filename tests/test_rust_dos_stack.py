"""Word stack transitions and refusals on a homegrown COM program."""
import os

import iced_x86 as ix
import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_stack import check_stack_segment, stack_plan
from test_rust_dos_access import machine as machine


PROGRAM = bytes.fromhex(
    "bc8001 b8efbe 50 5b 6aff "  # SP=180h, PUSH AX, POP BX, PUSH -1
    "e80200 ebfe "               # CALL 10fh, loop on return
    "683412 59 c20200"           # PUSH 1234h, POP CX, RET 2
).ljust(0x80, b"\0")

EVENTS = [
    ("PUSH", "w", 0x107, 0x17e, "0000", "efbe"),
    ("POP",  "r", 0x108, 0x17e, "efbe", "efbe"),
    ("PUSH", "w", 0x10a, 0x17e, "efbe", "ffff"),
    ("CALL", "w", 0x10f, 0x17c, "0000", "0d01"),
    ("PUSH", "w", 0x112, 0x17a, "0000", "3412"),
    ("POP",  "r", 0x113, 0x17a, "3412", "3412"),
    ("RET",  "r", 0x10d, 0x17c, "0d01", "0d01"),
]


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_stack_accesses(tmp_path, real_mode):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "STACK.COM"
    path.write_bytes(PROGRAM)
    with Project.create(tmp_path / "paired.fdb", path, image="com") as project:
        project.analyze()
        trials = []
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust,
                                  real_mode=real_mode and rust) as d:
                d.breakpoint("1000:017a", length=6, access="rw", view="instruction" if rust else "static")
                observations = []
                for mnemonic, access, ip, offset, old, new in EVENTS:
                    stop = d.run(timeout_ms=10000)
                    assert stop["outcome"] == "breakpoint"
                    regs = d.registers()
                    assert int(regs["instruction_pointer"], 16) == ip
                    if rust:
                        operand = stop["stop_reason"]["data_access"]
                        assert (operand["mnemonic"], operand["access"], operand["segment"],
                                operand["offset"], operand["before_hex"], operand["after_hex"]) == (
                                    mnemonic, access, "ss", offset, old, new)
                    observations.append((int(regs["general"]["esp"], 16) & 0xffff,
                                         d.memory("1000:017a", length=6)["hex"]))
                assert int(regs["general"]["ebx"], 16) & 0xffff == 0xbeef
                assert int(regs["general"]["ecx"], 16) & 0xffff == 0x1234
                trials.append(observations)
        assert trials[0] == trials[1]
        assert trials[0][-1] == (0x180, "34120d01ffff")


@pytest.mark.parametrize("machine", [bytes.fromhex(x + " ebfe") for x in (
    "cb", "c3", "e87f00",
)], indirect=True)
def test_reject_before_execution(machine):
    machine.breakpoint("1000:0100", access="rw")
    before = machine.status()
    with pytest.raises(UnqualifiedBoundary):
        machine.run(timeout_ms=3000)
    assert machine.status()["icount"] == before["icount"]


def _raw():
    ss = dict(selector="1000", base="00010000", limit="0000FFFF", attr="0093")
    return dict(system=dict(mode="real", segments=dict(ss=ss)))


@pytest.mark.parametrize("field,value", [("selector", "1001"), ("attr", "4093"),
                                         ("base", "00010001"), ("limit", "FFFFFFFF"), ("attr", None)])
def test_reject_unqualified_ss(field, value):
    raw = _raw()
    raw["system"]["segments"]["ss"][field] = value
    with pytest.raises(UnqualifiedBoundary):
        check_stack_segment(raw, 0x1000)


@pytest.mark.parametrize("code,sp", [("50", 1), ("58", 0xfffe), ("c20200", 0xfffc)])
def test_reject_stack_wrap_before_read(code, sp):
    data = bytes.fromhex(code)
    with pytest.raises(UnqualifiedBoundary, match="wrap"):
        stack_plan(None, ix.Decoder(16, data).decode(), data, dict(esp=sp, ss=0x1000), _raw())


@pytest.mark.parametrize("code", ["54", "5c", "6650", "2e58", "f3c3", "ff16f000",
                                  "9a00000000", "ff36f000", "8f06f000", "0e", "17"])
def test_reject_unsupported_forms_before_read(code):
    data = bytes.fromhex(code)
    with pytest.raises(UnqualifiedBoundary, match="aliases|Unsupported"):
        stack_plan(None, ix.Decoder(16, data).decode(), data, dict(esp=0x180, ss=0x1000), _raw())


@pytest.mark.parametrize("machine", [bytes.fromhex("bc8001 e80200 ebfe c3").ljust(0x80, b"\0")],
                         indirect=True)
def test_plain_return_reads_call_word(machine):
    machine.breakpoint("1000:017f", access="r")
    stop = machine.run(timeout_ms=5000)
    assert stop["steps"] == 3
    operand = stop["stop_reason"]["data_access"]
    assert operand["mnemonic"] == "RET" and operand["before_hex"] == operand["after_hex"] == "0601"
    assert machine.registers()["ip"] == "0106"
