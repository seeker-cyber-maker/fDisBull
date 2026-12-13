"""Explicit ECX/ESI/EDI string operations in an ordinary 16-bit COM."""
import os

import iced_x86 as ix
import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_strings import string_form, string_plan
from test_rust_dos_access import machine as machine


DATA = bytes.fromhex("11223344 55667788 99aa4455 66778899")
SETUP = bytes.fromhex(
    "8cd8 40 8ec0 "  # ES = DS + one paragraph
    "66beffffffff 66bfffffffff 6631c9 67f3a4 "  # zero ECX cannot consume invalid offsets
    "66b811223344 66be80010000 66bf90010000 66b902000000 fc f9"
)
# Code through next data stop, mnemonic, EAX, ECX, ESI, EDI, spans (linear index, length).
EVENTS = [
    ("67f366a5", "MOVSD", 0x44332211, 0, 0x188, 0x198, [(0, 8), (32, 8)]),
    ("66b978563412 67ad", "LODSW", 0x4433aa99, 0x12345678, 0x18a, 0x198, [(8, 2)]),
    ("67ab", "STOSW", 0x4433aa99, 0x12345678, 0x18a, 0x19a, [(40, 2)]),
    ("66b903000000 67f3ac", "LODSB", 0x4433aa66, 0, 0x18d, 0x19a, [(10, 3)]),
    ("b90300 f367aa", "STOSB", 0x4433aa66, 0, 0x18d, 0x19d, [(42, 3)]),
    ("be8801 bf9801 b90500 67f3a6", "CMPSB", 0x4433aa66, 2, 0x18b, 0x19b, [(8, 3), (40, 3)]),
    ("fd bf9d01 b90400 f267ae", "SCASB", 0x4433aa66, 2, 0x18b, 0x19b, [(44, 2)]),
    ("be8601 bfa601 b90300 f367a5", "MOVSW", 0x4433aa66, 0, 0x180, 0x1a0, [(2, 6), (50, 6)]),
]
CODE = SETUP + b"".join(bytes.fromhex(row[0]) for row in EVENTS)
RAM = DATA.ljust(32, b"\0") + DATA[:8].ljust(24, b"\0")


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires paired DOS debuggers")
def test_paired_native_index32_strings(tmp_path):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "INDEX32.COM"
    path.write_bytes((CODE + b"\xeb\xfe").ljust(128, b"\0") + RAM)
    with Project.create(tmp_path / "index.fdb", path, image="com") as project:
        project.analyze()
        trials = []
        for mode in ("dosbox", "v86", "real"):
            rust = mode != "dosbox"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend="rust-dos" if rust else "dosbox",
                                  deterministic=rust, real_mode=mode == "real") as d:
                d.breakpoint("1000:0180", length=len(RAM), access="rw", view="instruction" if rust else "static")
                ip = 0x100 + len(SETUP)
                memory = RAM
                results = []
                for code, name, eax, ecx, esi, edi, spans in EVENTS:
                    ip += len(bytes.fromhex(code))
                    stop = d.run(timeout_ms=10000)
                    assert stop["outcome"] == "breakpoint"
                    regs = d.registers()
                    # DOSBox-X can pause within REP. Require strictly decreasing
                    # ECX at that exact opcode, and compare completed endpoints.
                    width = {"B": 1, "W": 2, "D": 4}[name[-1]]
                    count = spans[0][1] // width
                    previous = ecx + count
                    while not rust and int(regs["instruction_pointer"], 16) != ip:
                        assert count > 1 and int(regs["instruction_pointer"], 16) == ip - len(bytes.fromhex(code.split()[-1]))
                        left = int(regs["general"]["ecx"], 16)
                        assert ecx < left < previous
                        previous = left
                        stop = d.run(timeout_ms=10000)
                        assert stop["outcome"] == "breakpoint"
                        regs = d.registers()
                    assert int(regs["instruction_pointer"], 16) == ip, (name, mode, regs["ip"])
                    assert tuple(int(regs["general"][k], 16) for k in ("eax", "ecx", "esi", "edi")) == (
                        eax, ecx, esi, edi)
                    flags = int(regs["flags"], 16) & 0xcd5
                    current = bytes.fromhex(d.memory("1000:0180", length=len(RAM))["hex"])
                    results.append((ip, flags, current))
                    if rust:
                        assert not stop["rep_restarts"]
                        ops = stop["stop_reason"]["data_accesses"]
                        for op, (offset, size) in zip(ops, spans, strict=True):
                            source = offset < 32
                            write = not source and name.startswith(("MOVS", "STOS"))
                            assert op["access"] == ("w" if write else "r")
                            assert op["segment"] == ("ds" if source else "es")
                            assert op["offset"] == 0x180 + offset - (0 if source else 16)
                            assert op["linear"] == d.runtime_base + 0x80 + offset
                            assert op["mnemonic"] == name and op["length"] == size
                            assert op["before_hex"] == memory[offset:offset + size].hex()
                            assert op["after_hex"] == current[offset:offset + size].hex()
                            assert op["changed"] == (op["before_hex"] != op["after_hex"])
                            assert op["address_bits"] == 32 and op["eflags_after"] & 0xcd5 == flags
                            assert op["native_fetch"] and not op["hardware_bus_observed"]
                            if name in ("CMPSB", "SCASB"):
                                assert op["repeat_count"] == size
                                assert op["requested_count"] == size + ecx
                                assert op["direction"] == ("descending" if name == "SCASB" else "ascending")
                    memory = current
                assert memory == RAM[:40] + bytes.fromhex("99aa666666") + bytes(5) + DATA[2:8]
                trials.append(results)
        assert trials[0] == trials[1] == trials[2]


def _plan(code="67f3a4", *, mode="real", cr0="00000010", limit=256, malformed=False, **updates):
    data = bytes.fromhex(code)
    ins = ix.Decoder(16, data, ip=0x100).decode()
    regs = dict(eip=0x100, cs=0x1000, ds=0x1000, es=0x1001, esi=0x180, edi=0x190,
                ecx=2, eax=0x12345678, eflags=0x202)
    regs.update(updates)
    cache = {name: dict(selector=f"{regs[name]:04x}", base=f"{regs[name]*16:08x}", limit="0000ffff",
                        attr="0093") for name in ("ds", "es")}
    if malformed:
        cache["es"]["selector"] = "1000"
    raw = dict(cr0=cr0, system=dict(mode=mode, code32=False, segments=cache))

    class NoReads:
        def memory(self, *args, **kwargs):
            pytest.fail("Unqualified or empty string should not read any operand")

    return string_plan(NoReads(), ins, data, regs, raw, index32=True, max_string_bytes=limit)


@pytest.mark.parametrize("updates", [
    dict(esi=0x10180), dict(edi=0x10190), dict(esi=0xffff), dict(edi=0xfffe),
    dict(esi=0, eflags=0x602), dict(edi=1, eflags=0x602), dict(ecx=0x10000, limit=65535),
    dict(ecx=0x10001), dict(esi=0x1a1), dict(code="67f3a6", esi=0x1a1),
    dict(edi=0xf0), dict(es=0xa000), dict(malformed=True), dict(mode="protected", cr0="00000011"),
    dict(cr0="80000011", mode="v86", eflags=0x20202), dict(eflags=0x20202),
    dict(code="6767a4"), dict(code="67f2a4"), dict(code="2e67ad"), dict(code="67f366a5", limit=7),
])
def test_reject_before_operand_read(updates):
    with pytest.raises(UnqualifiedBoundary):
        _plan(**updates)


def test_zero_ecx_skips_even_invalid_indexes():
    operands, after = _plan(esi=0xffffffff, edi=0x10190, ecx=0)
    assert not operands and (after["esi"], after["edi"], after["ecx"], after["eip"]) == (
        0xffffffff, 0x10190, 0, 0x103)


@pytest.mark.parametrize("machine", [
    bytes.fromhex("66bf90010000 " + setup + " 67f3a4 ebfe").ljust(0xa0, b"\0")
    for setup in ("66be80010000 66b900000100", "66be80010100 66b901000000")
], indirect=True)
def test_native_high_count_or_index_cannot_alias_low_word(machine):
    machine.step(3)
    machine.breakpoint("1000:0180", access="rw", length=32, view="instruction")
    before = machine.status()
    with pytest.raises(UnqualifiedBoundary, match="wraps|256 bytes"):
        machine.run(timeout_ms=5000)
    after = machine.status()
    assert after["paused"] and machine.memory("1000:0190", length=1)["hex"] == "00"
    assert all(before[k] == after[k] for k in ("state_seq", "stop_seq", "icount", "cs_ip"))


@pytest.mark.parametrize("machine", [
    bytes.fromhex("66be80010000 66bf90010000 66b902000000 f367a4 ebfe").ljust(0xa0, b"\0")
], indirect=True)
def test_indexed_string_never_enters_word_restart_or_overlay(machine):
    data = bytes.fromhex("f367a4")
    from fdisbull.rust_dos_overlay import _plan_substitution
    assert string_form(data) is None
    with pytest.raises(UnqualifiedBoundary, match="prefix"):
        _plan_substitution(data, dict(eip=0x112), session=machine, raw={})
    machine.step(3)
    before = machine.status()
    for view in ("rep-element", "dosbox-rep", "layered"):
        point = machine.breakpoint("1000:0180", access="rw", length=32, view=view)
        with pytest.raises(UnqualifiedBoundary, match="instruction view"):
            machine.run(timeout_ms=5000)
        machine.delete_breakpoint(point["breakpoint_id"])
    with pytest.raises(ValueError, match="repeated"):
        machine.breakpoint("1000:0180", access="rw", length=32, view="rep-boundary",
                           rep_boundaries=[dict(address="1000:0112", remaining_cx=1)])
    with pytest.raises(ValueError, match="repeated"):
        machine.step(mode="over")
    after = machine.status()
    assert after["paused"] and all(before[k] == after[k] for k in ("state_seq", "stop_seq", "icount", "cs_ip"))
