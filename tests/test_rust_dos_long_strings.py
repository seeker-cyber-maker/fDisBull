"""Opt-in long DOS string spans, with checked native instruction endpoints."""

import base64
import os

import iced_x86 as ix
import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_strings import string_plan

# The COM owns conventional DOS RAM. Keep both buffers clear of the PSP,
# running instructions and stack. Exercise high register halves throughout.
SEQUENCE = [
    ("fc 66be0000aaaa 66b800300000 8ed8 8ec0 66bf0000bbbb 66b9ffffcccc b05a f3aa", "STOSB", 65535),
    ("b80040 8ec0 66be0000aaaa 31ff b9ffff f3a4", "MOVSB", 65535),
    ("31f6 31ff b9ffff f3a6", "CMPSB", 65535),
    ("31f6 31ff b9ff3f f366a5", "MOVSD", 65532),
    ("be0040 bf0040 b90010 fd f366a5", "MOVSD", 16384),
    ("fc 31f6 b9ff7f f3ad", "LODSW", 65534),
    ("31ff b9ff7f b87654 f3ab", "STOSW", 65534),
    ("bf003e b033 aa bf0040 b90020 fd f2ae", "SCASB", 513),
]
PROGRAM = b"".join(bytes.fromhex(step[0]) for step in SEQUENCE) + b"\xeb\xfe"


def _trial(project, game, mode):
    rust = mode != "dosbox"
    executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
    with project.debugger(executable, game, backend="rust-dos" if rust else "dosbox",
                          deterministic=rust, real_mode=mode == "real") as d:
        if rust:
            points = {}
            for address in (0x30002, 0x40002, 0x44000, 0x43000):
                options = dict(max_string_bytes=65535) if not points else {}
                point = d.breakpoint(dict(space="linear", offset=address), access="rw", view="instruction", **options)
                points[address] = point["breakpoint_id"]
        rows = []
        ip = 0x100
        for code, mnemonic, size in SEQUENCE:
            ip += len(bytes.fromhex(code))
            if not rust:
                d.breakpoint(f"1000:{ip:04x}")
            hit = d.run(timeout_ms=15000)
            assert hit["outcome"] == "breakpoint"
            regs = d.registers()
            assert int(regs["instruction_pointer"], 16) == ip
            if rust:
                access = hit["stop_reason"]["data_access"]
                assert access["mnemonic"] == mnemonic
                assert access["length"] == size
                assert access["native_fetch"] and not access["hardware_bus_observed"]
                assert access["stop_unit"] == "instruction" and not hit["rep_restarts"]
                assert all(op["length"] == size for op in hit["stop_reason"]["data_accesses"])
                if mnemonic == "SCASB":
                    assert hit["stop_reason"]["breakpoint_ids"] == [points[0x44000]]
                    assert access["direction"] == "descending" and access["requested_count"] == 8192
                    assert access["repeat_count"] == size and access["offset"] == 0x3e00
                if mnemonic == "MOVSB":
                    assert hit["stop_reason"]["matched_operand_indices"][points[0x30002]] == [0]
                    assert hit["stop_reason"]["matched_operand_indices"][points[0x40002]] == [1]
            rows.append((ip, tuple(int(regs["general"][r], 16) for r in ("esi", "edi", "ecx", "eax")),
                         int(regs["flags"], 16) & 0xcd5))
        address = dict(space="linear", offset="0x00040000")
        if rust:
            destination = bytes.fromhex(d.memory(address, length=65535)["hex"])
        else:
            record = d.call("memory.read", dict(address=address, length=65535))
            destination = base64.b64decode(record["data_base64"], validate=True)
        expected = bytearray.fromhex("7654") * 32767 + b"Z"
        expected[0x3e00] = 0x33
        assert destination == expected
        return rows


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires stock Rust-DOS and prepared DOSBox-X")
def test_paired_long_strings(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    guest = game / "LONG.COM"
    guest.write_bytes(PROGRAM)
    with Project.create(tmp_path / "long.fdb", guest, image="com") as p:
        p.analyze()
        reference = _trial(p, game, "dosbox")
        for mode in ("real", "v86"):
            assert _trial(p, game, mode) == reference


def _plan(code, *, budget=None, cr0=0, mode="real", **overrides):
    # Invalid spans must fail before reading even the valid first operand.
    data = bytes.fromhex(code)
    regs = dict(cs=0x1000, ds=0x3000, es=0x4000, eip=0x100, eflags=2,
                ecx=0xffff, eax=0, esi=0, edi=0)
    regs.update(overrides)
    segments = {key: dict(base=f"{regs[key] * 16:08X}", limit="0000FFFF") for key in ("cs", "ds", "es")}
    raw = dict(cr0=f"{cr0:08X}", system=dict(mode=mode, code32=False, segments=segments))
    ins = ix.Decoder(16, data, ip=regs["eip"]).decode()
    options = {} if budget is None else dict(max_string_bytes=budget)
    return string_plan(None, ins, data, regs, raw, **options)


@pytest.mark.parametrize("budget", [True, 65536, 0, -1, "2048", 512.0])
def test_invalid_byte_limits_fail_even_for_zero_count(budget):
    with pytest.raises(ValueError, match="max_string_bytes"):
        _plan("f3a4", budget=budget, ecx=0)


@pytest.mark.parametrize("code,options,message", [
    ("f3a4", dict(edi=1), "wraps"),
    ("f3a4", dict(edi=65534, esi=65535, eflags=0x402), "wraps"),
    ("f3a4", dict(es=0x9fff), "conventional RAM"),
    ("f3a4", dict(es=0x3fff), "Overlapping"),
    ("f3a4", dict(es=0x0fff), "overwrite"),
    ("f366ab", dict(es=0x1000, edi=0x102, ecx=0x100), "overwrite"),
    ("f3aa", dict(cr0=0x80000000), "mode"),
    ("f3aa", dict(cr0=1, mode="v86"), "mode"),
    ("f3ac", dict(eflags=0x20002), "mode"),
    ("f3a6", dict(mode="protected"), "mode"),
    ("f2ae", dict(edi=0x400, ecx=0x401, eflags=0x402), "wraps"),
    ("f3a5", dict(ecx=32768), "65535 bytes"),
])
def test_long_spans_keep_string_guards(code, options, message):
    with pytest.raises(UnqualifiedBoundary, match=message):
        _plan(code, budget=65535, **options)


def test_byte_limit_covers_entire_potential_comparison_span():
    with pytest.raises(UnqualifiedBoundary, match="256 bytes"):
        _plan("f366a7", ecx=65)
    with pytest.raises(UnqualifiedBoundary, match="1 byte"):
        _plan("f3a7", budget=1, ecx=1)
    with pytest.raises(UnqualifiedBoundary, match="4095 bytes"):
        _plan("f266af", budget=4095, ecx=1024)
