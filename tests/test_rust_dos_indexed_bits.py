"""Address-size overrides on explicit shift, rotate and bit operands."""
import os

import iced_x86 as ix
import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_access import _instruction_plan
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_overlay import _plan_substitution
from test_rust_dos_access import machine as machine


SETUP = bytes.fromhex(
    "8cd8 40 8ec0 "   # ES = DS + 1, so ES data appears 16 bytes farther into the COM
    "66b8cdab3412 66bba0010000 66bfa4010000 66bda8010000 "
    "66b901000000 66baffffffff 66bcac010000"
)
DATA = bytes.fromhex("0180 8100 0240 0100 01000080 0100 0280 8100 0180 01000080")
SKIPPED = bytes.fromhex("67c02320 67c01309")  # zero masked count, full byte rotation through carry
# Instruction, mnemonic, segment, byte index into DATA, resulting bytes and CF (ZF=0 for scans).
EVENTS = [
    ("67d123",           "SHL", "ds", 0,  "0200", 1),
    ("67d127",           "SHL", "ds", 4,  "0480", 0),
    ("670fa30f",         "BT",  "ds", 4,  "0480", 0),
    ("67d26c4dfe",       "SHR", "ss", 8,  "00", 1),  # [ebp+ecx*2-2],CL
    ("6667c17c8dfc02",   "SAR", "ss", 8,  "000000e0", 0),
    ("67c0430208",       "ROL", "ds", 2,  "81", 1),  # full-width equal write
    ("2667d00b",         "ROR", "es", 16, "c0", 1),
    ("67d11424",         "RCL", "ss", 12, "0300", 0),  # [esp],1
    ("3e67d15d06",       "RCR", "ds", 14, "0140", 0),  # DS overrides EBP's SS
    ("670fab5706",       "BTS", "ds", 8,  "0080", 0),  # DX=-1 selects previous word
    ("670fb35706",       "BTR", "ds", 8,  "0000", 1),
    ("2667660fbb548b04", "BTC", "es", 20, "01000000", 1),  # EDX=-1 selects previous dword
    ("67660fba6c4b061f", "BTS", "ds", 8,  "000000e0", 1),  # unchanged set
    ("2e670fbc440b0d",   "BSF", "cs", 14, "0140", None),
    ("67660fbd7f04",     "BSR", "ds", 8,  "000000e0", None),  # EDI <- [EDI+4]
]


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires paired DOS debuggers")
@pytest.mark.parametrize("real_mode", [False, True])
@pytest.mark.parametrize("layered", [False, True])
def test_indexed_bit_operations(tmp_path, real_mode, layered):
    code = SKIPPED + b"".join(bytes.fromhex(event[0]) for event in EVENTS)
    ram = b"\x90" * len(code) if layered else code
    assert len(SETUP) + len(ram) + 2 <= 0xa0
    game = tmp_path / "guest"
    game.mkdir()
    program = game / "FIELDS.COM"
    program.write_bytes((SETUP + ram + b"\xeb\xfe").ljust(0xa0, b"\0") + DATA)
    with Project.create(tmp_path / "fields.fdb", program, image="com") as project:
        project.analyze()
        start = 0x100 + len(SETUP)
        if layered:
            layer = project.debug_layer("indexed fields", kind="execute", patches=[dict(
                address=f"1000:{start:04x}", expected_hex=ram.hex(), data_hex=code.hex())])["layer"]
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust,
                                  real_mode=real_mode and rust) as d:
                if layered:
                    d.layers([layer])
                view = ("layered" if layered else "instruction") if rust else "static"
                d.breakpoint("1000:01a0", length=len(DATA), access="rw", view=view)
                ip = start + len(SKIPPED)
                data = bytearray(DATA)
                for encoded, name, segment, index, new, carry in EVENTS:
                    ip += len(bytes.fromhex(encoded))
                    stop = d.run(timeout_ms=12000)
                    assert stop["outcome"] == "breakpoint", (encoded, backend)
                    regs = d.registers()
                    assert int(regs["instruction_pointer"], 16) == ip, (encoded, backend)
                    flags = int(regs["eflags" if rust else "flags"], 16)
                    if carry is None:
                        assert not flags & 0x40
                    else:
                        assert flags & 1 == carry, (encoded, backend)
                    expected = dict(eax=0x12340000 if carry is None else 0x1234abcd,
                                    ebx=0x1a0, ecx=1, edx=0xffffffff, ebp=0x1a8,
                                    edi=31 if name == "BSR" else 0x1a4, esp=0x1ac)
                    assert {k: int(regs["general"][k], 16) for k in expected} == expected
                    size = len(new) // 2
                    old = data[index:index + size].hex()
                    data[index:index + size] = bytes.fromhex(new)
                    assert d.memory("1000:01a0", length=len(DATA))["hex"] == data.hex(), (encoded, backend)
                    if rust:
                        op, = stop["stop_reason"]["data_accesses"]
                        offset = 0x1a0 + index - (16 if segment == "es" else 0)
                        access = "r" if name in ("BT", "BSF", "BSR") else "rw"
                        assert (op["address_bits"], op["segment"], op["offset"], op["length"]) == (
                            32, segment, offset, size)
                        assert op["linear"] == d.runtime_base + 0xa0 + index
                        assert (op["mnemonic"], op["access"], op["before_hex"], op["after_hex"]) == (
                            name, access, old, new)
                        assert op["changed"] == (new != old) and not op["hardware_bus_observed"]
                        assert op["native_fetch"] == (not layered)
                        if layered:
                            edits = stop["substitutions"]
                            if encoded == "67d123":
                                assert [s["data_accesses"] for s in edits[:-1]] == [[], []]
                            assert edits[-1]["guest_ram_bytes_written"] == (size if old != new else 0)
                            assert all(not s["patch_bytes_written"] for s in edits)
                assert d.memory(f"1000:{start:04x}", length=len(ram))["hex"] == ram.hex()


def _plan(code, *, layered=False, mode="real", cache=None, **updates):
    data = bytes.fromhex(code)
    regs = dict(eip=0x100, cs=0x1000, ds=0x1100, ss=0x1200, es=0x1300, eflags=0x202,
                ebx=0x180, edi=0x1a0, ebp=0x80, esp=0x100, ecx=2, edx=0xffffffff, eax=0)
    regs.update(updates)
    segments = {name: dict(selector=f"{regs[name]:04x}", base=f"{regs[name] * 16:08x}",
                           limit="0000ffff", attr="00f3" if mode == "v86" else "0093")
                for name in ("ds", "es", "ss", "cs")}
    if cache:
        segments["ds"].update(cache)
    raw = dict(system=dict(mode=mode, segments=segments))

    class Memory:
        def memory(self, address, *, length):
            return dict(hex="01" * length)

    if layered:
        return _plan_substitution(data, regs, session=Memory(), raw=raw)[2]
    ins = ix.Decoder(16, data, ip=regs["eip"]).decode()
    assert ins.len == len(data) and not ins.is_invalid
    return _instruction_plan(Memory(), ins, data, regs, raw)[0]


@pytest.mark.parametrize("code,segment,offset", [
    ("67d1644dfc", "ss", 0x80),          # EBP base
    ("67d1246b", "ds", 0x280),           # EBP index
    ("670fa30c2d04000000", "ds", 0x84),  # no base
    ("36670fa30f", "ss", 0x1a0),         # force SS on EDI
    ("2666670fbd442404", "es", 0x104),
    ("67d125feff0000", "ds", 0xfffe),    # last valid word
    ("670fab13", "ds", 0x17e),           # signed DX
    ("67660fbb13", "ds", 0x17c),         # signed EDX
])
@pytest.mark.parametrize("mode", ["real", "v86"])
def test_independent_segment_and_scaled_index(code, segment, offset, mode):
    for layered in (False, True):
        op, = _plan(code, layered=layered, mode=mode)
        assert op["address_bits"] == 32 and op["segment"] == segment and op["offset"] == offset
        assert op["linear"] == {"ds": 0x11000, "ss": 0x12000, "es": 0x13000}[segment] + offset


@pytest.mark.parametrize("code", ["67d123", "67c02320", "670fa30f", "67660fbb13"])
@pytest.mark.parametrize("cache", [
    dict(selector="1101"), dict(base="00010000"), dict(limit="ffffffff"), dict(attr="4093"),
])
def test_cache_must_agree_even_for_noop(code, cache):
    for layered in (False, True):
        with pytest.raises(UnqualifiedBoundary):
            _plan(code, layered=layered, cache=cache)


@pytest.mark.parametrize("code", ["67d123", "67c02320", "670fa30f", "67660fbb13"])
def test_unsupported_mode_and_absent_memory_context(code):
    for layered in (False, True):
        with pytest.raises(UnqualifiedBoundary):
            _plan(code, layered=layered, mode="protected")
    with pytest.raises(UnqualifiedBoundary):
        _plan_substitution(bytes.fromhex(code), dict(eip=0x100))


def test_address_arithmetic_uses_all_32_bits_before_dos_limit_check():
    # Scale overflow wraps at the x86 address size, never at 64 KiB.
    for code in ("67d124cb", "670fba24cb00"):
        op, = _plan(code, ecx=0x20000001)
        assert op["offset"] == 0x188 and op["linear"] == 0x11188


@pytest.mark.parametrize("code,regs", [
    ("67d123", dict(ebx=0x10180)), ("67d127", dict(edi=0xffff)),
    ("670fa30f", dict(edi=0x10180)), ("67c02320", dict(ebx=0x10180)),
    ("67d124cb", dict(ecx=0x2000)), ("67d123", dict(ds=0xa000)),
    ("67660fbb13", dict(ebx=3)), ("670fab13", dict(ebx=0x10000)),
    ("67660fa30b", dict(ebx=0xfffc, ecx=32)),
    ("67d123", dict(ds=0x1000, ebx=0x101)), ("670fab13", dict(ds=0x1000, ebx=0x102)),
])
def test_no_dos_alias_self_store_or_bit_displacement_wrap(code, regs):
    for layered in (False, True):
        with pytest.raises(UnqualifiedBoundary, match="segment boundary|conventional RAM|own instruction"):
            _plan(code, layered=layered, **regs)


@pytest.mark.parametrize("code", ["6767d123", "67670fa30f", "67d1e3", "670fa3cf", "6766d023",
                                  "266736d123", "64670fa30f", "f367d123", "f0670fab13"])
def test_invalid_67_prefix_combinations(code):
    for layered in (False, True):
        with pytest.raises(UnqualifiedBoundary):
            _plan(code, layered=layered)


@pytest.mark.parametrize("machine", [
    bytes.fromhex("66bba0010100 " + code + " ebfe").ljust(0xa4, b"\0")
    for code in ("67d123", "67c02320", "67660fba2b01", "670fbc03")
], indirect=True)
def test_high_index_refused_before_native_dispatch(machine):
    machine.step()
    machine.breakpoint("1000:01a0", length=4, access="rw", view="instruction")
    before = machine.status()
    with pytest.raises(UnqualifiedBoundary, match="segment boundary"):
        machine.run(timeout_ms=5000)
    after = machine.status()
    assert after["paused"] and machine.memory("1000:01a0", length=4)["hex"] == "00000000"
    for field in ("icount", "state_seq", "stop_seq", "cs_ip"):
        assert after[field] == before[field]
