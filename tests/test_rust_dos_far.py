"""Checked intersegment control transfers in an authored DOS executable."""
import os
from struct import pack, unpack

import iced_x86 as ix
import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_far import far_plan
from test_rust_dos_access import machine as machine


def _mz():
    module = bytearray(0x100)
    module[:13] = bytes.fromhex("9a00000200 bd6000 ff5e00 ebfe")  # CALL 2:0, BP=60h, CALL [BP]
    module[0x20:0x25] = bytes.fromhex("ea00000300")  # JMP 3:0
    module[0x30] = 0xcb  # RETF
    module[0x40:0x43] = bytes.fromhex("ff6e04")  # JMP [BP+4]
    module[0x50:0x53] = bytes.fromhex("ca0200")  # RETF 2
    module[0x60:0x68] = pack("<4H", 0, 4, 0, 5)
    relocations = b"".join(pack("<HH", offset, 0) for offset in (3, 0x23, 0x62, 0x66))
    header = pack("<14H", 0x5a4d, len(module) + 48, 1, 4, 3, 0, 0xffff, 0, 0xfe, 0, 0, 0, 28, 0)
    return (header + relocations).ljust(48, b"\0") + module


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")
@pytest.mark.parametrize("real_mode", [False, True])
def test_relocated_far_transfers(tmp_path, real_mode):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "FAR.EXE"
    path.write_bytes(_mz())
    with Project.create(tmp_path / "far.fdb", path, load_segment=0x1000) as project:
        project.analyze()
        trials = []
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust,
                                  real_mode=real_mode and rust) as d:
                view = "instruction" if rust else "static"
                base = int(d.registers()["cs"], 16)
                assert base != 0x1000
                table = pack("<4H", 0, base + 4, 0, base + 5).hex()
                assert d.memory("1000:0060", length=8)["hex"] == table
                frame = d.breakpoint("1000:00fa", length=4, access="rw", view=view)
                pointer = d.breakpoint("1000:0060", length=8, access="r", view=view)
                observations = []
                for mnemonic, offsets in [
                    ("CALL", [0xfc, 0xfa]), ("RETF", [0xfa, 0xfc]),
                    ("CALL", [0x60, 0xfc, 0xfa]), ("JMP", [0x64]), ("RETF", [0xfa, 0xfc]),
                ]:
                    stop = d.run(timeout_ms=5000)
                    assert stop["outcome"] == "breakpoint"
                    regs = d.registers()
                    ip, cs = unpack("<HH", bytes.fromhex(d.memory("1000:00fa", length=4)["hex"]))
                    observations.append((int(regs["cs"], 16) - base, int(regs["ip"], 16),
                                         int(regs["general"]["esp"], 16) & 0xffff, ip, cs - base))
                    if rust:
                        reason = stop["stop_reason"]
                        operands = reason["data_accesses"]
                        assert [op["offset"] for op in operands] == offsets
                        matches = {}
                        if mnemonic != "JMP":
                            matches[frame["breakpoint_id"]] = [len(offsets) - 2, len(offsets) - 1]
                        if offsets[0] in (0x60, 0x64):
                            matches[pointer["breakpoint_id"]] = [0]
                        assert reason["matched_operand_indices"] == matches
                        for op in operands:
                            is_pointer = op["offset"] < 0xfa
                            assert op["mnemonic"] == mnemonic and op["segment"] == "ss"
                            assert op["length"] == (4 if is_pointer else 2)
                            assert op["access"] == ("w" if mnemonic == "CALL" and not is_pointer else "r")
                            assert not op["hardware_bus_observed"]
                            if is_pointer:
                                target = pack("<HH", 0, int(regs["cs"], 16)).hex()
                                assert op["before_hex"] == op["after_hex"] == target
                trials.append(observations)
        assert trials[0] == trials[1] == [
            (2, 0, 0xfa, 5, 0), (0, 5, 0xfe, 5, 0), (4, 0, 0xfa, 11, 0),
            (5, 0, 0xfa, 11, 0), (0, 11, 0x100, 11, 0),
        ]


@pytest.mark.parametrize("machine", [
    bytes.fromhex("bc8001 8c0e7201 bb7001 ff1f ebfe cb").ljust(0x70, b"\0")
    + bytes.fromhex("0e010000").ljust(16, b"\0")
], indirect=True)
def test_same_cs_pointer_call(machine):
    machine.breakpoint("1000:0173", access="r", view="instruction")
    machine.breakpoint("1000:017c", access="rw", length=4, view="instruction")
    for mnemonic, ip in (("CALL", 0x10e), ("RETF", 0x10c)):
        stop = machine.run(timeout_ms=5000)
        assert stop["outcome"] == "breakpoint"
        assert int(machine.registers()["ip"], 16) == ip
        op = stop["stop_reason"]["data_access"]
        assert op["mnemonic"] == mnemonic
        if mnemonic == "CALL":
            assert op["segment"] == "ds" and op["offset"] == 0x170
            assert op["before_hex"] == pack("<HH", 0x10e, int(machine.registers()["cs"], 16)).hex()


@pytest.mark.parametrize("machine", [
    bytes.fromhex("bc" + sp + code + " ebfe").ljust(0x84, b"\0") for sp, code in (
        ("8001", "9a00000000"), ("8001", "ea00000000"), ("8001", "cb"),
        ("8001", "ff1e7901"), ("8001", "ff2efdff"), ("8001", "2eff1e7001"),
        ("8001", "f3cb"), ("8001", "66cb"), ("0300", "9a00000000"),
        ("faff", "ca0200"), ("0701", "ff1e7001"),
    )
], indirect=True)
def test_refuse_before_dispatch(machine):
    machine.step()
    machine.breakpoint("1000:0170", length=16, access="rw", view="instruction")
    before = machine.status()
    memory = machine.memory("1000:0170", length=16)["hex"]
    with pytest.raises(UnqualifiedBoundary):
        machine.run(timeout_ms=5000)
    after = machine.status()
    assert after["paused"] and machine.memory("1000:0170", length=16)["hex"] == memory
    for field in ("icount", "state_seq", "stop_seq", "cs_ip"):
        assert after[field] == before[field]


def _plan(code, session=None, **overrides):
    cache = dict(selector="1000", base="00010000", limit="0000ffff", attr="0093")
    raw = dict(system=dict(mode="real", segments=dict(ss=cache, ds=cache)))
    regs = dict(cs=0x1000, ss=0x1000, ds=0x1000, eip=0x100, esp=0x12340180,
                ebx=0x150, esi=0x22, eflags=0x202)
    regs.update(overrides)
    data = bytes.fromhex(code)
    return far_plan(session, ix.Decoder(16, data, ip=regs["eip"]).decode(), data, regs, raw)


@pytest.mark.parametrize("code,changes,reason", [
    ("ff1e7901", {}, "overlaps return frame"),
    ("ff58fe", {"ebx": 0xffff}, "would wrap"),  # BX+SI-2
    ("ff68f8", {"ebx": 0, "esi": 1}, "would wrap"),
    ("ff2efdff", {}, "crosses a segment"),
    ("caFFFF", {}, "stack pointer would wrap"),
    ("9a00000210", {"esp": 0x104}, "overlaps instruction"),
    ("9a00000210", {"eip": 0xfffb}, "wrapping far transfer"),
    ("f3cb", {}, "Prefixed"),
])
def test_far_rejection_before_any_read(code, changes, reason):
    with pytest.raises(UnqualifiedBoundary, match=reason):
        _plan(code, **changes)


def test_indexed_table_and_stack_word_order():
    class Memory:
        runtime_base = 0x10100
        module_size = 0x80

        def memory(self, address, *, length):
            value = {0x10170: "00001210", 0x1017e: "aaaa", 0x1017c: "bbbb"}[address["offset"]]
            assert length * 2 == len(value)
            return {"hex": value}

    operands, expected = _plan("ff58fe", Memory())  # CALL [BX+SI-2]
    assert [(op["offset"], op["before_hex"], op["after_hex"]) for op in operands] == [
        (0x170, "00001210", "00001210"), (0x17e, "aaaa", "0010"), (0x17c, "bbbb", "0301"),
    ]
    assert expected == dict(cs=0x1012, ss=0x1000, ds=0x1000, eip=0, esp=0x1234017c,
                            ebx=0x150, esi=0x22, eflags=0x202)
    with pytest.raises(UnqualifiedBoundary, match="aliases destination"):
        _plan("9a7c010010", Memory())
    with pytest.raises(UnqualifiedBoundary, match="mapped DOS image"):
        _plan("ea80010010", Memory())
