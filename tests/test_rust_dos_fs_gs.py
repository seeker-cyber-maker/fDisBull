"""386 FS/GS transfers, distinct address spaces and checked DOS substitutions."""

import os

import iced_x86 as ix
import pytest

from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_segments import check_loaded_segments
from test_rust_dos_layers import machine, start


paired = pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                            reason="requires paired DOS debuggers")
native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")


def _program(layered):
    # FS and GS differ from DS, ES and each other. Retain the high
    # halves of DX, SI and DI across 16-bit selector and offset changes.
    program = bytearray.fromhex(
        "bcf001 8cc8 40 8ee0 40 8ee8 "   # SP=01f0, FS=CS+1 and GS=CS+2
        "66bb80010000 66baefbe3412 "     # EBX=0180 and EDX=1234beef
        "66be8001bbaa 66bfc001ddcc b90200 fc")
    patches, stops = [], []
    # Segment loads are always native. An execute layer may only use
    # selectors as sources and for ordinary resolved memory operands.
    for code, can_edit, access in (
            ("8ce2", True, None),              # MOV DX,FS
            ("0fa0", True, None), ("0fa1", False, None),  # PUSH/POP FS
            ("0fa8", True, None), ("0fa9", False, None),  # PUSH/POP GS
            ("8c26d001", True, ("ds", "w", 0x1d0)),
            ("8c2ed401", True, ("ds", "w", 0x1d4)),
            ("8e26d001", False, ("ds", "r", 0x1d0)),
            ("8e2ed401", False, ("ds", "r", 0x1d4)),
            ("64a18001", True, ("fs", "r", 0x180)),
            ("65a38201", True, ("gs", "w", 0x182)),
            ("64678b03", True, ("fs", "r", 0x180)),
            ("65678b03", True, ("gs", "r", 0x180)),
            ("64f3a5", True, ("fs", "r", 0x180)),
            ("65ac", True, ("gs", "r", 0x184)),
            ("0fb436ce01", False, ("ds", "r", 0x1ce)),  # LFS SI,[01ce]
            ("0fb53ed201", False, ("ds", "r", 0x1d2))):  # LGS DI,[01d2]
        data = bytes.fromhex(code)
        if layered and can_edit:
            ram = b"\x90" * len(data)
            patches.append(dict(address=f"1000:{0x100+len(program):04x}", expected_hex=ram.hex(), data_hex=code))
        else:
            ram = data
        program.extend(ram)
        if access:
            stops.append((0x100 + len(program), code, layered and can_edit, access))
    program.extend(bytes.fromhex("ebfe"))
    program = program.ljust(0xf0, b"\0")
    program[0x80:0x82] = bytes.fromhex("9999")
    program[0x90:0x94] = bytes.fromhex("11223344")
    program[0xa0:0xa5] = bytes.fromhex("aabbccdd55")
    program[0xce:0xd6] = bytes.fromhex("4801000050010000")
    return program, patches, stops


@paired
@pytest.mark.parametrize("real_mode", [False, True])
@pytest.mark.parametrize("layered", [False, True])
def test_fs_gs_paired_ordinary_and_substituted(tmp_path, real_mode, layered):
    code, patches, stops = _program(layered)
    with machine(tmp_path, code.hex()) as p:
        if layered:
            layer = p.debug_layer("segments", kind="execute", patches=patches)["layer"]
        trials = []
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with p.debugger(exe, tmp_path / "game", backend=backend, deterministic=rust,
                            real_mode=rust and real_mode) as d:
                if layered:
                    d.layers([layer])
                cs = int(d.registers()["cs"], 16)
                view = ("layered" if layered else "instruction") if rust else ("execute" if layered else "static")
                d.breakpoint("1000:0180", length=96, access="rw", view=view)
                trial = []
                for ip, expected, edit, access in stops:
                    hit = d.run(timeout_ms=10000)
                    assert hit["outcome"] == "breakpoint", (backend, expected, hit)
                    regs = d.registers()
                    # DOSBox-X can pause at REP MOVSW after the first
                    # word. Verify this exact prefix before finishing.
                    if not rust and expected == "64f3a5" and int(regs["ip"], 16) == ip - 3:
                        general = regs["general"]
                        assert [int(general[k], 16) for k in ("esi", "edi", "ecx")] == [
                            0xaabb0182, 0xccdd01c2, 1]
                        assert d.memory("1000:01c0", length=4)["hex"] == "11220000"
                        hit = d.run(timeout_ms=10000)
                        assert hit["outcome"] == "breakpoint"
                        regs = d.registers()
                    assert int(regs["ip"], 16) == ip, (backend, expected)
                    assert [int(regs["segments"][name], 16) - cs for name in ("fs", "gs")] == [1, 2]
                    values = regs["general"]
                    assert int(values["edx"], 16) == 0x12340000 | (cs + 1)
                    if rust:
                        op = hit["stop_reason"]["data_access"]
                        assert (op["segment"], op["access"], op["offset"]) == access
                        assert op["execution_bytes"] == expected and op["native_fetch"] is not edit
                        assert not op["hardware_bus_observed"]
                    trial.append((ip, *(int(values[name], 16) for name in ("esi", "edi", "ecx")),
                                  int(values["eax"], 16) & 0xffff if expected.startswith(("64", "65")) else None))
                assert d.memory("1000:0180", length=2)["hex"] == "9999"
                assert d.memory("1000:01a0", length=5)["hex"] == "aabb112255"
                assert d.memory("1000:01c0", length=4)["hex"] == "11223344"
                assert d.memory("1000:01ee", length=2)["hex"] == (cs+2).to_bytes(2, "little").hex()
                assert d.memory("1000:0100", length=128)["hex"] == code[:128].hex()
                assert int(values["eax"], 16) & 0xffff == 0xbb55
                assert trial[-1][1:4] == (0xaabb0148, 0xccdd0150, 0)
                trials.append(trial)
        assert trials[0] == trials[1]


@native
def test_fs_alias_can_read_but_never_overwrite_substituted_code(tmp_path, monkeypatch):
    # FS:00fa aliases CS:010a. MOV AX,FS and LODSB use the real selector
    # and read from the unmodified byte beneath the substitution.
    code = "8cc8 40 8ee0 befa00 9090 90909090 ebfe"
    with machine(tmp_path, code) as p, start(p, tmp_path) as d:
        d.step(4)
        d.layer_patch("read selector", "1000:0108", kind="execute", expected_hex="9090", data_hex="8ce0")
        d.step()
        assert d.registers()["ax"] == d.registers()["segments"]["fs"]
        d.layers([])

        def forbidden(*args, **kwargs):
            pytest.fail("Refused substitution attempted a guest write")

        with monkeypatch.context() as patch:
            patch.setattr(d.probe, "write_memory", forbidden)
            patch.setattr(d.probe, "write_registers", forbidden)
            for op in ("64a3fa00", "8ee0", "8ee8", "0fa1", "0fa9", "0fb407", "0fb507"):
                d.layer_patch(op, "1000:010a", kind="execute", expected_hex="90" * (len(op)//2), data_hex=op)
                before = d.status()
                with pytest.raises(UnqualifiedBoundary, match="substitution"):
                    d.step()
                assert d.status()["state_seq"] == before["state_seq"]
                d.layers([])
        d.layer_patch("read underlay", "1000:010a", kind="execute", expected_hex="9090", data_hex="64ac")
        hit = d.step()
        op, = hit["substitutions"][0]["data_accesses"]
        assert op["segment"] == "fs" and op["offset"] == 0xfa and op["before_hex"] == "90"
        assert int(d.registers()["ax"], 16) & 0xff == 0x90


def _plan(code, *, ebx=0x180, fs=0x1001, gs=0x1002, corrupt=None, reads=None):
    from fdisbull.rust_dos_access import _instruction_plan

    regs = dict(cs=0x1000, ds=0x1000, es=0x1000, ss=0x1000, fs=fs, gs=gs, ebx=ebx,
                eax=0x1122, esi=0x180, edi=0x1a0, ecx=2, esp=0x102, eflags=2, eip=0x100)
    caches = {k: dict(selector=f"{regs[k]:04x}", base=f"{regs[k] * 16:08x}", limit="0000ffff", attr="0093")
              for k in ("cs", "ss", "ds", "es", "fs", "gs")}
    if corrupt:
        caches[corrupt[0]][corrupt[1]] = corrupt[2]
    raw = dict(cr0="00000000", system=dict(mode="real", code32=False, segments=caches))
    data = bytes.fromhex(code)
    ins = ix.Decoder(16, data, ip=0x100).decode()
    assert not ins.is_invalid and ins.len == len(data)

    class Memory:
        def memory(self, address, *, length):
            if reads is None:
                pytest.fail("Unqualified extended segment reached RAM")
            reads.append(address["offset"])
            return {"hex": "00" * length}

    return _instruction_plan(Memory(), ins, data, regs, raw)


@pytest.mark.parametrize("field,value", [
    ("base", "00010000"), ("limit", "ffffffff"), ("attr", "00f3"), ("selector", "1000")])
@pytest.mark.parametrize("code,segment", [
    ("8ee0", "fs"), ("8ce0", "fs"), ("0fa9", "gs"), ("0fa0", "fs"),
    ("0fb407", "fs"), ("0fb507", "gs"), ("648b07", "fs"), ("65678b03", "gs"),
    ("64ac", "fs"), ("65f3a4", "gs")])
def test_cache_required_before_extended_operand(code, segment, field, value):
    with pytest.raises(UnqualifiedBoundary, match="cache"):
        _plan(code, corrupt=(segment, field, value))


@pytest.mark.parametrize("code,name", [
    ("8ee0", "fs"), ("8ee8", "gs"), ("0fa1", "fs"), ("0fa9", "gs"),
    ("0fb407", "fs"), ("0fb507", "gs")])
def test_same_selector_reload_requires_verified_cache(code, name):
    ins = ix.Decoder(16, bytes.fromhex(code)).decode()
    regs = {name: 0x1001}
    cache = dict(selector="1001", base="00010010", limit="0000ffff", attr="0093")
    raw = dict(system=dict(mode="real", segments={name: cache}))
    check_loaded_segments(ins, regs, regs, raw)
    cache["attr"] = "4093"
    with pytest.raises(UnqualifiedBoundary, match="cache"):
        check_loaded_segments(ins, regs, regs, raw)


@pytest.mark.parametrize("code,params", [
    ("648b4701", dict(ebx=0xffff)), ("65678b4301", dict(ebx=0xffffffff)),
    ("65678b03", dict(ebx=0x10180)), ("648b07", dict(fs=0xa000)), ("65a1ffff", {}),
    ("64658b07", {}), ("64268b07", {}), ("26648b07", {}), ("648bc3", {}),
    ("640fa0", {}), ("650fb407", {}), ("64d7", {}), ("64d127", {}), ("65aa", {})])
def test_extended_refuses_wrap_non_ram_and_unsupported_forms(code, params):
    with pytest.raises(UnqualifiedBoundary):
        _plan(code, **params)


@pytest.mark.parametrize("code,linear", [("648b47fe", 0x1018e), ("65678b43fe", 0x1019e)])
def test_extended_negative_disp8_is_not_offset_wrap(code, linear):
    reads = []
    operands, _, _ = _plan(code, reads=reads)
    assert reads == [linear] and operands[0]["offset"] == 0x17e


@pytest.mark.parametrize("code", ["0fa0", "0fa8", "8c260001", "8c2e0001"])
def test_selector_store_must_not_overlap_current_instruction(code):
    with pytest.raises(UnqualifiedBoundary, match="own instruction"):
        _plan(code, reads=[])
