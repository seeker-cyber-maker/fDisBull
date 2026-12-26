"""Checked LEA and LEAVE on a homegrown 16-bit COM program."""
import os

import iced_x86 as ix
import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_frame import frame_plan
from test_rust_dos_access import machine as machine


PROGRAM = bytes.fromhex(
    "66bc60013412 66bd80017856 "  # SP=160h, BP=180h with distinct high words
    "66bbfeffbc9a be0400 "       # BX=fffeh, SI=4
    "8d987e01 "                  # LEA BX,[BX+SI+17eh] wraps to 180h
    "8d46fe "                    # LEA AX,[BP-2]
    "c9 ebfe"                    # LEAVE, spin at 11dh
).ljust(0x80, b"\0") + bytes.fromhex("efbe")


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_frame_teardown(tmp_path, real_mode):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "FRAME.COM"
    path.write_bytes(PROGRAM)
    with Project.create(tmp_path / "frame.fdb", path, image="com") as project:
        project.analyze()
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust,
                                  real_mode=real_mode and rust) as d:
                # Cover the old SP, both LEA results and the saved BP.
                d.breakpoint("1000:0160", length=34, access="rw", view="instruction" if rust else "static")
                stop = d.run(timeout_ms=10000)
                assert stop["outcome"] == "breakpoint"
                regs = d.registers()
                assert int(regs["instruction_pointer"], 16) == 0x11d
                general = regs["general"]
                assert int(general["eax"], 16) & 0xffff == 0x17e
                assert int(general["ebx"], 16) == 0x9abc0180
                assert int(general["esp"], 16) == 0x12340182
                assert int(general["ebp"], 16) == 0x5678beef
                assert d.memory("1000:0180", length=2)["hex"] == "efbe"
                if rust:
                    assert stop["steps"] == 7
                    [operand] = stop["stop_reason"]["data_accesses"]
                    assert (operand["mnemonic"], operand["access"], operand["segment"],
                            operand["offset"], operand["length"]) == ("LEAVE", "r", "ss", 0x180, 2)
                    assert operand["before_hex"] == operand["after_hex"] == "efbe"
                    assert not operand["hardware_bus_observed"]


def test_absolute_lea_does_not_dereference():
    data = bytes.fromhex("8d26ffff")
    regs = dict(esp=0xabcd0000, eflags=0x202)
    operands, expected = frame_plan(None, ix.Decoder(16, data).decode(), data, regs, None)
    assert operands == []
    assert expected == dict(regs, esp=0xabcdffff, eip=4)


@pytest.mark.parametrize("code", ["668d00", "678d00", "2e8d00", "f38d00", "8dc0",
                                  "66c9", "67c9", "36c9", "f2c9", "c8000000"])
def test_reject_unsupported_frame_before_read(code):
    data = bytes.fromhex(code)
    with pytest.raises(UnqualifiedBoundary):
        frame_plan(None, ix.Decoder(16, data).decode(), data, {}, None)


@pytest.mark.parametrize("ss,bp,attr,reason", [
    (0x1000, 0xfffe, "0093", "wrap"), (0x1000, 0xffff, "0093", "wrap"),
    (0x1000, 0x180, "4093", "stack segment"),
    (0, 0x4ff, "0093", "conventional RAM"), (0x9fff, 15, "0093", "conventional RAM"),
])
def test_reject_unsafe_frame_before_read(ss, bp, attr, reason):
    cache = dict(selector=f"{ss:04x}", base=f"{ss * 16:08x}", limit="0000ffff", attr=attr)
    raw = dict(system=dict(mode="real", segments=dict(ss=cache)))
    data = b"\xc9"
    with pytest.raises(UnqualifiedBoundary, match=reason):
        frame_plan(None, ix.Decoder(16, data).decode(), data, dict(ss=ss, ebp=bp), raw)


@pytest.mark.parametrize("machine", [bytes.fromhex(code + " ebfe") for code in ("678d00", "66c9")],
                         indirect=True)
def test_refuse_prefixed_frame_without_dispatch(machine):
    machine.breakpoint("1000:0100", access="rw")
    before = machine.status()
    with pytest.raises(UnqualifiedBoundary, match="frame instruction"):
        machine.run(timeout_ms=3000)
    assert machine.status()["icount"] == before["icount"]
