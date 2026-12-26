"""Direct register overlays use original aliases, preserve RAM and check flags."""
import os

import pytest

from fdisbull.rust_dos_native_fetch import can_replace
from fdisbull.rust_dos_overlay import _plan_substitution
from test_rust_dos_layers import machine
from test_rust_dos_native_fetch import _fixture


BASE = "step_fetch_accumulator_v1"
REG = "step_fetch_reg_v1"
# ADD AH,AL, MOV BL,AH, SUB AL,AH, CMP AL,AH, MOV AH,AL,
# ADD AX,AX, SUB BX,BX, CMP AX,AX. Each MOV preserves the prior flags.
STEPS = [
    ("00c4", 0x8001, 0x8001, 0x890), ("88e3", 0x8001, 0x8080, 0x890),
    ("2ac4", 0x8081, 0x8080, 0x885), ("3ac4", 0x8081, 0x8080, 0),
    ("8ae0", 0x8181, 0x8080, 0), ("03c0", 0x0302, 0x8080, 0x801),
    ("2bdb", 0x0302, 0, 0x044), ("39c0", 0x0302, 0, 0x044),
]


def test_reg_feature_adds_only_the_exact_modrm_register_forms():
    session, before, initial, _, calls = _fixture()
    before["ram_bytes"] = "9090"
    old = {BASE, "step_fetch_integer_v1"}
    new = old | {REG}
    allowed = {0, 1, 2, 3, 0x28, 0x29, 0x2a, 0x2b, 0x38, 0x39, 0x3a, 0x3b, 0x88, 0x89, 0x8a, 0x8b}
    for op in range(256):
        for modrm in range(256):
            before["execution_bytes"] = bytes([op, modrm]).hex()
            session._native_feature = old.__contains__
            existing = can_replace(session, before, initial)
            session._native_feature = new.__contains__
            added = op in allowed and modrm >= 0xc0
            assert int(can_replace(session, before, initial)) - int(existing) == int(added), (op, modrm)
    for code in ("8a", "8ac090", "668bc0", "6703c0", "f029c0"):
        assert not can_replace(session, dict(before, execution_bytes=code, ram_bytes="90" * (len(code)//2)), initial)
    row = dict(before, execution_bytes="00c4")
    assert not can_replace(session, row, dict(initial, breakpoints=1))
    session._native_feature = {REG}.__contains__
    assert not can_replace(session, row, initial)
    assert not calls


def test_reg_aliases_preserve_upper_halves_flags_and_other_registers():
    regs = dict(_fixture()[1]["registers"], eax=0x12347f01, ebx=0xabcd8001, eflags=0x603)
    for code, ax, bx, flags in STEPS:
        expected = dict(regs, eax=0x12340000 | ax, ebx=0xabcd0000 | bx,
                        eflags=0x602 | flags, eip=regs["eip"] + 2)
        changes, undefined, operands = _plan_substitution(bytes.fromhex(code), regs)
        assert not operands and not undefined and {**regs, **changes} == expected
        regs = expected


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_register_overlay(tmp_path, native, real_mode):
    reference = os.environ.get("FDISBULL_DOSBOX")
    binary = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN" if native else "RUST_DOS_BIN")
    if not reference or not binary:
        pytest.skip("requires DOSBox-X and the selected Rust-DOS executable")
    setup = bytes.fromhex("66b8017f3412 66bb0180cdab")
    patch = bytes.fromhex("".join(row[0] for row in STEPS))
    base = bytes([0x90]) * len(patch)
    image = setup + base + bytes.fromhex("ebfe") + bytes(15)
    with machine(tmp_path, image.hex()) as p:
        layer = p.debug_layer("registers", kind="execute", patches=[
            dict(address="1000:010c", expected_hex=base.hex(), data_hex=patch.hex())])["layer"]
        for rust in (False, True):
            options = dict(backend="rust-dos", deterministic=True, native_extensions=native,
                           real_mode=real_mode) if rust else dict(backend="dosbox")
            with p.debugger(binary if rust else reference, tmp_path / "game", **options) as d:
                if rust:
                    d.step(count=2)
                d.layers([layer])
                for i, (code, ax, bx, flags) in enumerate(STEPS):
                    ip = 0x10e + 2*i
                    if rust:
                        before = d.status()
                        result = d.step()
                        row, = result["substitutions"]
                        assert row["native_fetch"] is native and result["native_fetch_steps"] == int(native)
                        assert result["status"]["icount"] == before["icount"] + int(native)
                        assert row["guest_ram_bytes_written"] == row["patch_bytes_written"] == 0
                        assert not row["data_accesses"] and row["undefined_eflags_mask"] == 0
                        if native:
                            stop = result["status"]["stop"]
                            receipt = row["fetch"]
                            assert stop["fetch"] == receipt and stop["op"] == receipt["op"]
                            assert receipt["verified"] and receipt["dispatched"] and receipt["substitution"]
                            assert receipt["data"] is None and bytes.fromhex(receipt["effective"]).hex() == code
                            assert bytes.fromhex(receipt["expected"]).hex() == "9090"
                    else:
                        point = d.breakpoint(f"1000:{ip:04x}", view="execute")
                        assert d.run(timeout_ms=5000)["outcome"] == "breakpoint"
                        d.delete_breakpoint(point["breakpoint_id"])
                    regs = d.registers()
                    assert int(regs["instruction_pointer"], 16) == ip
                    assert int(regs["general"]["eax"], 16) == 0x12340000 | ax
                    assert int(regs["general"]["ebx"], 16) == 0xabcd0000 | bx
                    assert int(regs["eflags" if rust else "flags"], 16) & 0x8d5 == flags
                    assert d.memory("1000:0100", length=len(image))["hex"] == image.hex()
    assert (tmp_path / "game/LOOP.COM").read_bytes() == image
