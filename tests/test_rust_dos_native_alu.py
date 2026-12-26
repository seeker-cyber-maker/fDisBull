"""Independent AL/AX execute-layer checks for exact, unprefixed immediates."""
import os

import pytest

from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_native_fetch import can_replace
from fdisbull.rust_dos_overlay import RustDOSOverlayMixin, _plan_substitution
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_layers import machine
from test_rust_dos_native_fetch import _fixture


FEATURES = {"step_fetch_accumulator_v1", "step_fetch_alu_imm_v1"}
# Starting at EAX=12347F7Fh. CMP preserves EAX even on signed overflow or a borrow.
STEPS = [
    ("0401", 0x7f80, 0x890), ("2c81", 0x7fff, 0x095), ("3cff", 0x7fff, 0x044),
    ("050100", 0x8000, 0x894), ("2d0100", 0x7fff, 0x814), ("3d0080", 0x7fff, 0x885),
    ("050180", 0x0000, 0x055), ("3c01", 0x0000, 0x095),
]


def test_alu_immediate_gates_and_independent_endpoints():
    session, before, status, _, calls = _fixture()
    regs = dict(before["registers"], eax=0x12347f7f, eflags=0x603)
    for code, ax, flags in STEPS:
        data = bytes.fromhex(code)
        row = dict(before, execution_bytes=code, ram_bytes="90" * len(data))
        for name in FEATURES:
            session._native_feature = {name}.__contains__
            assert not can_replace(session, row, status)
        session._native_feature = FEATURES.__contains__
        assert can_replace(session, row, status)
        assert not can_replace(session, row, dict(status, breakpoints=1))
        expected = dict(regs, eax=0x12340000 | ax, eflags=0x602 | flags, eip=regs["eip"] + len(data))
        changes, undefined, operands = _plan_substitution(data, regs)
        assert not operands and not undefined and {**regs, **changes} == expected
        regs = expected
    for code in ("04", "0501", "2c0100", "3d010000", "660501000000", "1401", "80c001", "0107"):
        assert not can_replace(session, dict(before, execution_bytes=code, ram_bytes="90" * (len(code) // 2)), status)
    assert not calls


@pytest.mark.parametrize("fault", [None, "flags", "eax", "ram", "effective"])
def test_alu_receipt_is_checked_against_the_plan_and_live_ram(fault):
    session, before, initial, reply, calls = _fixture()
    session._native_feature = FEATURES.__contains__
    session.runtime_base, session.module_size, session._layer_generation = 0x10100, 64, 1
    session._guest_ns = lambda status: status["icount"]
    session._substitution_ranges = RustDOSOverlayMixin._substitution_ranges.__get__(session)
    session.probe._request_deadline = None
    before.update(project_address="0x10100", execution_bytes="050100")
    before["registers"].update(eax=0x12347fff, eflags=0x203)
    reply["fetch"]["effective"] = "05 01 00" if fault != "effective" else "05 02 00"
    # Even mutually consistent stop and register replies must match the
    # arithmetic predicted independently from the original paused CPU.
    flags = "0A96" if fault != "flags" else "0A97"
    reply["registers"].update(eax="12348000" if fault != "eax" else "00008000",
                              eflags="0000" + flags, flags=flags, ax="8000")
    raw = session.probe.registers()
    old = dict(raw, eax="12347FFF", ax="7FFF", eflags="00000203", flags="0203",
               eip="00000100", ip="0100", state_seq=9, stop_seq=8)
    final = session._raw_status()
    session.probe.registers = lambda: raw if calls else old
    session._raw_status = lambda: final if calls else initial
    if fault == "ram":
        session.memory = lambda *args, **kwargs: dict(hex="050100")
    if fault:
        with pytest.raises((RustDOSProbeError, UnqualifiedBoundary)):
            RustDOSOverlayMixin._apply_substitution(session, before)
        assert session.closed
    else:
        _, row = RustDOSOverlayMixin._apply_substitution(session, before)
        assert row["native_fetch"] and row["fetch"]["verified"] and not session.closed
    assert len(calls) == 1 and calls[0][0] == "step_fetch"


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_alu_immediate_overlay(tmp_path, native, real_mode):
    reference = os.environ.get("FDISBULL_DOSBOX")
    binary = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN" if native else "RUST_DOS_BIN")
    if not reference or not binary:
        pytest.skip("requires DOSBox-X and the selected Rust-DOS executable")
    patch = bytes.fromhex("".join(code for code, _, _ in STEPS))
    base = bytes([0x90]) * len(patch)
    image = bytes.fromhex("66b87f7f3412") + base + bytes.fromhex("ebfe") + bytes(15)
    with machine(tmp_path, image.hex()) as p:
        layer = p.debug_layer("immediates", kind="execute", patches=[
            dict(address="1000:0106", expected_hex=base.hex(), data_hex=patch.hex())])["layer"]
        for rust in (False, True):
            options = dict(backend="rust-dos", deterministic=True, native_extensions=native,
                           real_mode=real_mode) if rust else dict(backend="dosbox")
            with p.debugger(binary if rust else reference, tmp_path / "game", **options) as d:
                if rust:
                    d.step()
                d.layers([layer])
                ip = 0x106
                for code, ax, flags in STEPS:
                    size = len(bytes.fromhex(code))
                    ip += size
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
                            assert bytes.fromhex(receipt["effective"]).hex() == code
                            assert bytes.fromhex(receipt["expected"]) == bytes([0x90]) * size
                    else:
                        point = d.breakpoint(f"1000:{ip:04x}", view="execute")
                        assert d.run(timeout_ms=5000)["outcome"] == "breakpoint"
                        d.delete_breakpoint(point["breakpoint_id"])
                    regs = d.registers()
                    assert int(regs["instruction_pointer"], 16) == ip
                    assert int(regs["general"]["eax"], 16) == 0x12340000 | ax
                    assert int(regs["eflags" if rust else "flags"], 16) & 0x8d5 == flags
                    assert d.memory("1000:0100", length=len(image))["hex"] == image.hex()
    assert (tmp_path / "game/LOOP.COM").read_bytes() == image
