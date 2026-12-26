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


@pytest.mark.parametrize("code,sp", [
    ("50", 1), ("58", 0xfffe), ("c20200", 0xfffc),
    ("60", 15), ("61", 0xfff0), ("9c", 1),
])
def test_reject_stack_wrap_before_read(code, sp):
    data = bytes.fromhex(code)
    with pytest.raises(UnqualifiedBoundary, match="wrap"):
        stack_plan(None, ix.Decoder(16, data).decode(), data, dict(esp=sp, ss=0x1000), _raw())


@pytest.mark.parametrize("code", ["54", "5c", "6650", "2e58", "f3c3", "ff16f000",
                                  "2e60", "6761", "f39c", "9a00000000", "ff36f000", "8f06f000", "0e", "17"])
def test_single_stack_operand_planner_rejects_other_forms(code):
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


FRAME_PROGRAM = bytes.fromhex(
    "bc8001 b81111 b92222 ba3333 bb4444 bd5555 be6666 bf7777 "
    "3d1111 9c 60 "  # CMP AX,1111h, PUSHF, PUSHA
    "66b8ffff3412 bf0000 61 ebfe"  # Change EAX and DI, then POPA
).ljust(0x80, b"\0")
FRAME = "7777666655557e014444333322221111"


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_flags_and_register_frame(tmp_path, real_mode):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "FRAME.COM"
    path.write_bytes(FRAME_PROGRAM)
    with Project.create(tmp_path / "frame.fdb", path, image="com") as project:
        project.analyze()
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust,
                                  real_mode=real_mode and rust) as d:
                d.breakpoint("1000:016e", length=18, access="rw", view="instruction" if rust else "static")
                if rust:
                    discarded = d.breakpoint("1000:0174", length=2, access="r", view="instruction")
                for mnemonic, ip, sp, spans in [
                    ("PUSHF", 0x11c, 0x17e, [(0x17e, 2)]),
                    ("PUSHA", 0x11d, 0x16e, [(0x16e, 16)]),
                    ("POPA", 0x127, 0x17e, [(0x16e, 6), (0x176, 8)]),
                ]:
                    stop = d.run(timeout_ms=10000)
                    assert stop["outcome"] == "breakpoint"
                    regs = d.registers()
                    assert int(regs["instruction_pointer"], 16) == ip
                    assert int(regs["general"]["esp"], 16) & 0xffff == sp
                    flags = bytes.fromhex(d.memory("1000:017e", length=2)["hex"])
                    assert int.from_bytes(flags, "little") & 0x8d5 == 0x44
                    if mnemonic != "PUSHF":
                        assert d.memory("1000:016e", length=16)["hex"] == FRAME
                    if rust:
                        reason = stop["stop_reason"]
                        assert discarded["breakpoint_id"] not in reason["breakpoint_ids"]
                        operands = reason["data_accesses"]
                        assert [(op["offset"], op["length"]) for op in operands] == spans
                        assert all(op["mnemonic"] == mnemonic and op["access"] ==
                                   ("r" if mnemonic == "POPA" else "w") for op in operands)
                        if mnemonic == "PUSHF":
                            assert int.from_bytes(flags, "little") == int(regs["eflags"], 16) & 0xffff
                assert int(regs["general"]["eax"], 16) == 0x12341111
                assert int(regs["general"]["edi"], 16) & 0xffff == 0x7777


def test_refuse_v86_pushf_with_insufficient_iopl():
    raw = _raw()
    raw["system"]["mode"] = "v86"
    raw["system"]["segments"]["ss"]["attr"] = "00f3"
    data = b"\x9c"
    with pytest.raises(UnqualifiedBoundary, match="IOPL"):
        stack_plan(None, ix.Decoder(16, data).decode(), data,
                   dict(esp=0x180, ss=0x1000, eflags=0x22202), raw)


@pytest.mark.parametrize("code,sp", [("60", 0x18), ("61", 8)])
def test_refuse_frame_straddling_video_memory(code, sp):
    raw = _raw()
    raw["system"]["segments"]["ss"].update(selector="9fff", base="0009fff0")
    data = bytes.fromhex(code)
    with pytest.raises(UnqualifiedBoundary, match="conventional RAM"):
        stack_plan(None, ix.Decoder(16, data).decode(), data, dict(esp=sp, ss=0x9fff), raw)


@pytest.mark.parametrize("machine", [
    bytes.fromhex("bc8001 " + code + " ebfe").ljust(0x80, b"\0") for code in (
        "ff167d01",  # target pointer and return slot overlap by a byte
        "ff367e01",  # stack word aliases source
        "ff267001",  # target offset 0000h leaves the original image
        "ff16ffff",  # crosses a segment boundary
        "ff1e7001",  # far call
        "ff2e7001",  # far jump
        "ffd4",      # CALL SP
        "ffe4",      # JMP SP
        "fff4",      # PUSH SP, alternative encoding
        "8fc4",      # POP SP, alternative encoding
        "2eff367001", "668f067001", "67ff10",
    )
] + [bytes.fromhex("bc7e01 8f067f01 ebfe").ljust(0x82, b"\0")], indirect=True)
def test_unsafe_word_transfer_keeps_the_stopped_state(machine):
    machine.step()
    machine.breakpoint("1000:0170", access="rw", length=16, view="instruction")
    before = machine.status()
    data = machine.memory("1000:0170", length=16)["hex"]
    with pytest.raises(UnqualifiedBoundary):
        machine.run(timeout_ms=5000)
    after = machine.status()
    assert after["paused"] and machine.memory("1000:0170", length=16)["hex"] == data
    for field in ("icount", "state_seq", "stop_seq", "cs_ip"):
        assert before[field] == after[field]


@pytest.mark.parametrize("machine", [
    bytes.fromhex("bc8001 66b812342143 fff0 8fc3 ebfe").ljust(0x80, b"\0")
], indirect=True)
def test_modrm_register_stack_encodings_preserve_word_and_stack(machine):
    machine.breakpoint("1000:017e", access="rw", length=2)
    for mnemonic, mode, sp in [("PUSH", "w", "017E"), ("POP", "r", "0180")]:
        hit = machine.run(timeout_ms=5000)
        event = hit["stop_reason"]["data_access"]
        assert (event["mnemonic"], event["access"], event["after_hex"]) == (mnemonic, mode, "1234")
        assert machine.registers()["sp"] == sp
    assert machine.registers()["bx"] == "3412"
