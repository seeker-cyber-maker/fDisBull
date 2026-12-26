"""Authored packed and unpacked decimal programs crossing checked data stops."""
import os

import iced_x86 as ix
import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_access import _check_result, _instruction_plan
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_overlay import _plan_substitution
from test_rust_dos_access import machine as machine


# AX, ordinary arithmetic before adjustment, adjustment, final AX,
# defined arithmetic flags to check, expected bits.
CASES = [
    (0x0045, "0438", "27", 0x0083, 0xd5, 0x90),  # 45 + 38
    (0x0099, "0401", "27", 0x0000, 0xd5, 0x55),  # decimal carry
    (0x0098, "0498", "27", 0x0096, 0xd5, 0x95),  # binary + decimal carry
    (0x1230, "0420", "27", 0x1250, 0xd5, 0x04),  # preserve AH
    (0x0042, "2c17", "2f", 0x0025, 0xd5, 0x10),
    (0x0000, "2c01", "2f", 0x0099, 0xd5, 0x95),  # decimal borrow
    (0x0020, "2c20", "2f", 0x0000, 0xd5, 0x44),
    (0x0008, "0407", "37", 0x0105, 0x11, 0x11),  # unpacked carry
    (0x0009, "0409", "37", 0x0108, 0x11, 0x11),  # AF from binary add
    (0x0001, "0402", "37", 0x0003, 0x11, 0),
    (0x0302, "2c07", "3f", 0x0205, 0x11, 0x11),  # unpacked borrow
    (0x0908, "2c02", "3f", 0x0906, 0x11, 0),
    (0x0051, "", "d40a", 0x0801, 0xc4, 0),  # 81 into 8 and 1
    (0x1264, "", "d40a", 0x0a00, 0xc4, 0x44),
    (0xffff, "", "d40a", 0x1905, 0xc4, 0x04),
    (0x0705, "", "d50a", 0x004b, 0xc4, 0x04),
    (0x1909, "", "d50a", 0x0003, 0xc4, 0x04),  # 259 wraps to AL
    (0x01fa, "39db", "37", 0x0300, 0x11, 0x11),  # AAA low-byte overflow
    (0x1000, "9e", "3f", 0x0e0a, 0x11, 0x11),  # SAHF supplies AF for AAS
    (0x1000, "9e", "2f", 0x10fa, 0xd5, 0x95),  # DAS low adjustment borrows
    (0x1094, "9e", "27", 0x109a, 0xd5, 0x94),  # high test uses original AL
    (0x0115, "9e", "27", 0x0175, 0xd5, 0x01),  # incoming CF
]
PAIRED = pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                            reason="requires paired DOS debuggers")


@PAIRED
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_decimal_results_and_flags(tmp_path, real_mode):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "DECIMAL.COM"
    code = bytearray.fromhex("66b800003412")  # EAX upper half must survive
    stops = []
    for ax, arithmetic, adjust, result, mask, flags in CASES:
        code += b"\xb8" + ax.to_bytes(2, "little") + bytes.fromhex(arithmetic + adjust)
        code += bytes.fromhex("a30002")  # store AX, preserving the adjustment flags
        # Only register setup and ordinary arithmetic can share a native block.
        batched = 0 if arithmetic in ("", "9e") else 2 + int(not stops)
        stops.append((0x100 + len(code), result, mask, flags, batched))
    assert len(code) + 2 <= 0x100
    path.write_bytes((code + b"\xeb\xfe").ljust(0x100, b"\0") + bytes.fromhex("8300"))
    with Project.create(tmp_path / "decimal.fdb", path, image="com") as project:
        project.analyze()
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust,
                                  real_mode=real_mode and rust) as d:
                options = dict(view="instruction", max_steps=256) if rust else {}
                d.breakpoint("1000:0200", access="w", length=2, **options)
                previous = "8300"
                for ip, result, mask, flags, batched in stops:
                    stop = d.run(timeout_ms=10000)
                    assert stop["outcome"] == "breakpoint"
                    regs = d.registers()
                    assert int(regs["instruction_pointer"], 16) == ip
                    assert int(regs["general"]["eax"], 16) == 0x12340000 | result
                    assert int(regs["eflags" if rust else "flags"], 16) & mask == flags
                    new = result.to_bytes(2, "little").hex()
                    assert d.memory("1000:0200", length=2)["hex"] == new
                    if rust:
                        operand = stop["stop_reason"]["data_access"]
                        assert (operand["mnemonic"], operand["access"], operand["offset"]) == ("MOV", "w", 0x200)
                        assert (operand["before_hex"], operand["after_hex"]) == (previous, new)
                        assert operand["changed"] == (new != previous)
                        assert operand["native_fetch"] and not operand["hardware_bus_observed"]
                        assert stop["batched_steps"] == batched
                    previous = new


@PAIRED
@pytest.mark.parametrize("real_mode", [False, True])
def test_paused_daa_supplies_carry_to_native_adc(tmp_path, real_mode):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "CARRY.COM"
    # Substitute DAA for NOP. ADC AH,0 must consume the restored decimal carry.
    path.write_bytes(bytes.fromhex("b89900 0401 90 80d400 a38001 ebfe").ljust(0x82, b"\0"))
    with Project.create(tmp_path / "carry.fdb", path, image="com") as project:
        project.analyze()
        layer = project.debug_layer("decimal carry", kind="execute", patches=[
            dict(address="1000:0105", expected_hex="90", data_hex="27")])["layer"]
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust,
                                  real_mode=real_mode and rust) as d:
                d.layers([layer])
                d.breakpoint("1000:0180", access="w", length=2, view="layered" if rust else "static")
                stop = d.run(timeout_ms=10000)
                assert stop["outcome"] == "breakpoint"
                assert int(d.registers()["instruction_pointer"], 16) == 0x10c
                assert d.memory("1000:0180", length=2)["hex"] == "0001"
                assert d.memory("1000:0105", length=1)["hex"] == "90"
                if rust:
                    assert stop["native_steps"] == 4
                    adjust, = stop["substitutions"]
                    assert adjust["execution_bytes"] == "27" and adjust["undefined_eflags_mask"] == 0x800
                    assert not adjust["native_fetch"] and not adjust["data_accesses"]
                    assert not adjust["guest_ram_bytes_written"] and not adjust["patch_bytes_written"]


def _bcd(n):
    tens, ones = divmod(n, 10)
    return tens * 16 + ones


def _szp(byte):
    parity = 4 if bin(byte).count("1") % 2 == 0 else 0
    return (byte & 0x80) | (0x40 if not byte else 0) | parity


@pytest.mark.parametrize("code,sign,limit", [("27", 1, 100), ("2f", -1, 100), ("37", 1, 10), ("3f", -1, 10)])
def test_decimal_pairs_with_carry_or_borrow(code, sign, limit):
    from fdisbull.rust_dos_scalar import scalar_result

    # Predict the adjusted answer with decimal arithmetic independently
    # of the binary operands, nibble corrections and CPU flag formulas.
    ins = ix.Decoder(16, bytes.fromhex(code)).decode()
    for a in range(limit):
        for b in range(limit):
            for carry in (0, 1):
                binary = _bcd(a) + sign * (_bcd(b) + carry)
                units = a % 10 + sign * (b % 10 + carry)
                initial = 0x23ec6 | int(not 0 <= binary <= 255) | (0x10 if not 0 <= units <= 15 else 0)
                regs = dict(eax=0xabcd0700 | (binary & 255), eflags=initial)
                result, old, undefined = scalar_result(ins, regs)
                high, low = divmod(a + sign * (b + carry), limit)
                if limit == 100:
                    answer = 0xabcd0700 | _bcd(low)
                    status = _szp(_bcd(low)) | int(bool(high)) | (0x10 if not 0 <= units < 10 else 0)
                    assert undefined == 0x800
                else:
                    answer = 0xabcd0000 | ((7 + high) << 8) | low
                    status = 0x11 if high else 0
                    assert undefined == 0x8c4
                assert result["eax"] == answer and old is None
                assert result["eflags"] & ~undefined == (initial & ~0x8d5) | status


@pytest.mark.parametrize("code", ["d40a", "d50a"])
def test_conversion_byte_domains(code):
    from fdisbull.rust_dos_scalar import scalar_result

    ins = ix.Decoder(16, bytes.fromhex(code)).decode()
    for ax in range(256 if code == "d40a" else 65536):
        result, old, undefined = scalar_result(ins, dict(eax=0xabcd0000 | ax, eflags=0x23ed7))
        if code == "d40a":
            answer = ((ax // 10) << 8) + ax % 10
        else:
            answer = ((ax // 256) * 10 + (ax % 256)) % 256
        assert result["eax"] == 0xabcd0000 | answer
        assert result["eflags"] & ~0x811 == (0x23ed7 & ~0x8d5) | _szp(answer & 255)
        assert undefined == 0x811 and old is None


@pytest.mark.parametrize("code", ["27", "2f", "37", "3f", "d40a", "d50a"])
def test_adjustment_flags_and_paused_substitution(code):
    data = bytes.fromhex(code)
    regs = dict(eip=0x100, eax=0x12340406, eflags=0x23ed7)
    ins = ix.Decoder(16, data, ip=0x100).decode()
    operands, expected, undefined = _instruction_plan(None, ins, data, regs, {})
    assert not operands and expected["eip"] == 0x100 + len(data)
    _check_result(expected, dict(expected, eflags=expected["eflags"] ^ undefined), undefined, [])
    for bit in (1, 4, 16, 64, 128, 0x200, 0x400, 0x800, 0x20000):
        if not bit & undefined:
            with pytest.raises(UnqualifiedBoundary, match="register or flags"):
                _check_result(expected, dict(expected, eflags=expected["eflags"] ^ bit), undefined, [])
    changes, ignored, memory = _plan_substitution(data, regs)
    assert ignored == undefined and not memory
    assert {**regs, **changes} == expected
    assert expected["eflags"] & undefined == regs["eflags"] & undefined


@pytest.mark.parametrize("code", ["6627", "672f", "2e37", "f33f", "66d40a", "f2d50a", "d400", "d410", "d500", "d510"])
def test_reject_prefixed_or_non_decimal_forms(code):
    data = bytes.fromhex(code)
    regs = dict(eip=0x100, eax=0x1234, eflags=0x202)
    with pytest.raises(UnqualifiedBoundary):
        _instruction_plan(None, ix.Decoder(16, data, ip=0x100).decode(), data, regs, {})
    with pytest.raises(UnqualifiedBoundary):
        _plan_substitution(data, regs)


@pytest.mark.parametrize("machine", [bytes.fromhex(code + " a32001 ebfe").ljust(34, b"\0")
                                      for code in ("d400", "d510", "6627")], indirect=True)
def test_rejection_precedes_native_step(machine):
    machine.breakpoint("1000:0120", access="w", length=2, view="instruction", max_steps=256)
    before = machine.status()
    with pytest.raises(UnqualifiedBoundary):
        machine.run(timeout_ms=5000)
    after = machine.status()
    assert after["paused"] and machine.memory("1000:0120", length=2)["hex"] == "0000"
    for field in ("icount", "state_seq", "stop_seq", "cs_ip"):
        assert after[field] == before[field]
