"""Explicit scalar 67h addresses inside ordinary 16-bit DOS segments."""
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from test_rust_dos_access import machine as machine


SETUP = "6631c0 66bb80010000 66bd80010000 66bc80010000 66b902000000"
DATA = "112233445566778899aabbccddeeff00"
# instruction, segment, relative byte, access, resulting bytes, EAX
EVENTS = [
    ("678b03",           "ds", 0, "r",  "1122",     0x2211),      # [ebx]
    ("6789444dfc",       "ss", 0, "w",  "1122",     0x2211),      # [ebp+ecx*2-4]
    ("678a642402",       "ss", 2, "r",  "33",       0x3311),      # [esp+2]
    ("678b042d02000000", "ds", 2, "r",  "3344",     0x4433),      # [ebp*1+2]
    ("266789048b",       "es", 8, "w",  "3344",     0x4433),      # es:[ebx+ecx*4]
    ("67668b84cbf4ffffff", "ds", 4, "r", "55667788", 0x88776655), # [ebx+ecx*8-12]
    ("6667a38c010000",   "ds", 12, "w", "55667788", 0x88776655),  # moffs32
    ("3e67fe4508",       "ds", 8, "rw", "34",       0x88776655),  # ds:[ebp+8]
    ("2e67a088010000",   "cs", 8, "r",  "34",       0x88776634),  # cs:moffs32
    ("67668b1b",         "ds", 0, "r",  "11223344", 0x88776634),  # ebx <- [ebx]
]
PROGRAM = bytes.fromhex(SETUP + " ".join(row[0] for row in EVENTS) + " ebfe").ljust(128, b"\0") + bytes.fromhex(DATA)


@pytest.mark.skipif(not os.environ.get("FDISBULL_DOSBOX"), reason="requires paired DOS debuggers")
@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_address32_stops(tmp_path, real_mode, native):
    binary = "FDISBULL_NATIVE_RUST_DOS_BIN" if native else "RUST_DOS_BIN"
    if not os.environ.get(binary):
        pytest.skip("requires " + binary)
    game = tmp_path / "game"
    game.mkdir()
    program = game / "INDEX.COM"
    program.write_bytes(PROGRAM)
    with Project.create(tmp_path / "index.fdb", program, image="com") as project:
        project.analyze()
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            exe = os.environ[binary if rust else "FDISBULL_DOSBOX"]
            with project.debugger(exe, game, backend=backend, deterministic=rust,
                                  real_mode=rust and real_mode, native_extensions=rust and native) as d:
                expected = bytearray.fromhex(DATA)
                d.breakpoint("1000:0180", length=len(expected), access="rw",
                             view="instruction" if rust and not native else "static")
                ip = 0x100 + len(bytes.fromhex(SETUP))
                for code, segment, offset, access, value, eax in EVENTS:
                    ip += len(bytes.fromhex(code))
                    event = d.run(timeout_ms=8000)
                    assert event["outcome"] == "breakpoint", (code, backend)
                    regs = d.registers()
                    assert int(regs["instruction_pointer"], 16) == ip, (code, backend)
                    assert int(regs["general"]["eax"], 16) == eax, (code, backend)
                    size = len(value) // 2
                    prior = expected[offset:offset + size].hex()
                    expected[offset:offset + size] = bytes.fromhex(value)
                    assert d.memory("1000:0180", length=len(expected))["hex"] == expected.hex()
                    if rust:
                        assert event["status"]["cpu_mode"] == ("real" if real_mode else "v86")
                        op, = event["stop_reason"]["data_accesses"]
                        if native:
                            assert event["access_view"] == "native"
                            assert op["execution_bytes"] == code
                            assert op["native_data_access"]["width"] == size
                            assert op["linear"] == int(regs["segments"][segment], 16) * 16 + 0x180 + offset
                            assert op["access"] == access[0]
                            assert (op["reads"], op["writes"]) == (int("r" in access), int("w" in access))
                        else:
                            assert (op["address_bits"], op["segment"], op["offset"]) == (32, segment, 0x180 + offset)
                            assert op["access"] == access
                        assert (op["before_hex"], op["after_hex"]) == (prior, value)
                        assert op["changed"] == (prior != value)
                        assert op["native_fetch"] and not op["hardware_bus_observed"]
                assert int(regs["general"]["ebx"], 16) == 0x44332211


@pytest.mark.parametrize("machine", [
    bytes.fromhex("66bb80010100 " + code + " ebfe").ljust(132, b"\0") for code in (
        "678b03",         # EBX's high word is nonzero
        "67a180010100",   # moffs32 cannot alias the low word
        "6766a3fdff0000", # dword spans the segment end
    )
], indirect=True)
def test_out_of_segment_refused_before_step(machine):
    machine.step(1)
    machine.breakpoint("1000:0180", access="rw")
    before = machine.status()
    with pytest.raises(UnqualifiedBoundary, match="segment boundary"):
        machine.run(timeout_ms=3000)
    after = machine.status()
    for key in ("cs_ip", "icount", "state_seq", "stop_seq"):
        assert before[key] == after[key]


def _plan(code, *, ds_cache=None, **registers):
    import iced_x86 as ix
    from fdisbull.rust_dos_access import _instruction_plan

    regs = dict(cs=0x1000, ds=0x1100, ss=0x1200, es=0x1300, eip=0x100, eflags=2, eax=0, ebp=0x80, ebx=0x100)
    regs.update(registers)
    segments = {name: dict(base=f"{regs[name]*16:08x}", limit="0000ffff", selector=f"{regs[name]:04x}", attr="0093")
                for name in ("cs", "ds", "ss", "es")}
    if ds_cache:
        segments["ds"].update(ds_cache)
    raw = dict(system=dict(mode="real", segments=segments))
    data = bytes.fromhex(code)
    ins = ix.Decoder(16, data, ip=regs["eip"]).decode()
    assert ins.len == len(data) and not ins.is_invalid

    class Memory:
        def memory(self, address, *, length):
            return {"hex": "00" * length}

    return _instruction_plan(Memory(), ins, data, regs, raw)


@pytest.mark.parametrize("code, segment, offset", [
    ("678b4500", "ss", 0x80),           # EBP base
    ("678b046b", "ds", 0x200),          # EBP index
    ("678b04e3", "ds", 0x100),          # no index, ignored scale
    ("678b042d80000000", "ds", 0x100),  # no base
    ("36678b03", "ss", 0x100),          # explicit SS
    ("678b83fefe0000", "ds", 0xfffe),   # last valid word with disp32
])
def test_distinct_segments(code, segment, offset):
    operands, _, _ = _plan(code)
    op, = operands
    assert (op["segment"], op["offset"]) == (segment, offset)
    assert op["linear"] == {"ds": 0x11000, "ss": 0x12000}[segment] + offset


@pytest.mark.parametrize("code", [
    "67678b03", "2667368b03", "6666678b03", "64678b03", "65678b03",
    "f3678b03", "67d1e3", "67ff33", "678d03", "67ad", "67d7", "678e03",
    "2e67a300010000", "67a1ffff0000",
])
def test_other_forms_still_refused(code):
    with pytest.raises(UnqualifiedBoundary):
        _plan(code)


def test_execute_substitution_requires_live_segment_context():
    from fdisbull.rust_dos_overlay import _plan_substitution
    with pytest.raises(UnqualifiedBoundary, match="prefix"):
        _plan_substitution(bytes.fromhex("678b03"), {"eip": 0x100}, session=object())


@pytest.mark.parametrize("cache", [
    {"base": "00010000"}, {"selector": "1111"}, {"limit": "ffffffff"}, {"attr": "4093"},
])
def test_requires_ordinary_segment_cache(cache):
    with pytest.raises(UnqualifiedBoundary):
        _plan("678b03", ds_cache=cache)


def test_full_width_index_math_and_conventional_ram():
    with pytest.raises(UnqualifiedBoundary, match="segment boundary"):
        _plan("678b04cb", ecx=0x2000)  # [ebx+ecx*8] cannot wrap at 64 KiB
    with pytest.raises(UnqualifiedBoundary, match="conventional RAM"):
        _plan("678b03", ds=0xa000)
    operands, _, _ = _plan("678b04cb", ecx=0x20000001)  # wrap at 4 GiB
    assert operands[0]["offset"] == 0x108
