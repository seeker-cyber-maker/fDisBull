"""Segment transfers in an authored DOS COM program."""

import os

import iced_x86 as ix
import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_segments import check_loaded_segments, segment_plan
from test_rust_dos_access import machine as machine


PROGRAM = bytes.fromhex(
    "bc8001 0e 07 1e 1f 16 07 "  # Three segment pushes, each paired with a pop
    "b83412 8ec0 06 1f "          # ES=1234, PUSH ES, POP DS
    "8cc8 8ed8 8c068001 8c068001 "  # Restore DS from CS, store ES twice
    "8e1e8201 8ed8 "              # Load DS from its old mapping, then restore
    "66bb8001cdab c407 c51f ebfe"  # LES AX,[BX], LDS BX,[BX] (overwrites both inputs)
).ljust(0x80, b"\0") + bytes.fromhex("00007856")


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_segment_accesses(tmp_path, real_mode):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "SEG.COM"
    path.write_bytes(PROGRAM)
    with Project.create(tmp_path / "seg.fdb", path, image="com") as project:
        project.analyze()
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust,
                                  real_mode=real_mode and rust) as d:
                d.breakpoint("1000:017e", length=6, access="rw", view="instruction" if rust else "static")
                cs = int(d.registers()["cs"], 16)
                for ip, mnemonic, ds, es, sp in (
                    (0x104, "PUSH", cs, cs, 0x17e), (0x105, "POP", cs, cs, 0x180),
                    (0x106, "PUSH", cs, cs, 0x17e), (0x107, "POP", cs, cs, 0x180),
                    (0x108, "PUSH", cs, cs, 0x17e), (0x109, "POP", cs, cs, 0x180),
                    (0x10f, "PUSH", cs, 0x1234, 0x17e), (0x110, "POP", 0x1234, 0x1234, 0x180),
                    (0x118, "MOV", cs, 0x1234, 0x180), (0x11c, "MOV", cs, 0x1234, 0x180),
                    (0x120, "MOV", 0x5678, 0x1234, 0x180),
                    (0x12a, "LES", cs, 0x5678, 0x180), (0x12c, "LDS", 0x5678, 0x5678, 0x180),
                ):
                    stop = d.run(timeout_ms=10000)
                    assert stop["outcome"] == "breakpoint"
                    regs = d.registers()
                    assert int(regs["ip"], 16) == ip
                    assert int(regs["general"]["esp"], 16) & 0xffff == sp
                    assert int(regs["segments"]["ds"], 16) == ds
                    assert int(regs["segments"]["es"], 16) == es
                    stack = cs if ip < 0x10f else 0x1234
                    data = "00007856" if ip < 0x118 else "34127856"
                    assert d.memory("1000:017e", length=6)["hex"] == stack.to_bytes(2, "little").hex() + data
                    if rust:
                        op = stop["stop_reason"]["data_access"]
                        assert op["mnemonic"] == mnemonic
                        assert op["access"] == ("w" if mnemonic == "PUSH" or ip in (0x118, 0x11c) else "r")
                        assert op["segment"] == ("ss" if ip <= 0x110 else "ds")
                        assert op["offset"] == (0x17e if ip <= 0x110 else 0x182 if ip == 0x120 else 0x180)
                        if ip == 0x11c:
                            assert op["before_hex"] == op["after_hex"] == "3412" and not op["changed"]
                        if ip >= 0x12a:
                            assert op["length"] == 4 and op["before_hex"] == op["after_hex"] == data
                assert int(regs["general"]["eax"], 16) & 0xffff == 0x1234
                assert int(regs["general"]["ebx"], 16) == 0xabcd1234


@pytest.mark.parametrize("machine", [
    bytes.fromhex(code + " ebfe").ljust(0x80, b"\0") for code in (
        "17", "8ed0", "668ee0", "668ce0", "2e1e", "668cd8", "678e18", "26c407",
        "8e1effff", "c51efdff", "0fb2067001",
    )
], indirect=True, ids=["pop-ss", "mov-ss", "wide-load-fs", "wide-store-fs", "cs-push", "wide-mov",
                       "wide-address", "es-les", "word-wrap", "pointer-wrap", "lss"])
def test_unsupported_segment_forms_preserve_stop(machine):
    machine.breakpoint("1000:0170", access="rw", length=16, view="instruction")
    before = machine.status()
    with pytest.raises(UnqualifiedBoundary):
        machine.run(timeout_ms=5000)
    after = machine.status()
    assert after["paused"]
    for key in ("state_seq", "stop_seq", "icount", "cs_ip"):
        assert after[key] == before[key]


@pytest.mark.parametrize("code,name", [("07", "es"), ("1f", "ds"), ("8ed8", "ds"),
                                       ("8e07", "es"), ("c407", "es"), ("c51f", "ds")])
@pytest.mark.parametrize("field,value", [("selector", "1001"), ("attr", "00F3"),
                                         ("base", "00010001"), ("limit", "FFFFFFFF")])
def test_same_selector_still_requires_cache_readback(code, name, field, value):
    ins = ix.Decoder(16, bytes.fromhex(code)).decode()
    cache = dict(selector="1000", base="00010000", limit="0000FFFF", attr="0093")
    raw = dict(system=dict(mode="real", segments={name: cache}))
    regs = {name: 0x1000}
    check_loaded_segments(ins, regs, regs, raw)
    cache[field] = value
    with pytest.raises(UnqualifiedBoundary, match="cache"):
        check_loaded_segments(ins, regs, regs, raw)


def test_register_segment_moves_preserve_high_word_and_do_not_report_memory():
    cache = dict(selector="1000", base="00010000", limit="0000FFFF", attr="0093")
    raw = dict(system=dict(mode="real", segments={"ds": cache}))
    regs = dict(ds=0x1000, eax=0xdeadbeef, eip=0x100)
    for code, changes in (("8cd8", dict(eax=0xdead1000)), ("8ed8", dict(ds=0xbeef))):
        data = bytes.fromhex(code)
        ins = ix.Decoder(16, data, ip=0x100).decode()
        assert segment_plan(None, ins, data, regs, raw) == ([], dict(regs, eip=0x102, **changes))
