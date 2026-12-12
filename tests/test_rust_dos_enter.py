"""Checked stack frame creation and teardown on an authored DOS COM image."""

import os

import iced_x86 as ix
import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from fdisbull.rust_dos_frame import frame_plan
from test_rust_dos_access import machine as machine


# Distinct upper halves detect accidental full-register assignments. Reuse
# the same saved-BP slot to exercise an unchanged write with no local space.
PROGRAM = bytes.fromhex(
    "66bc80017856 66bdefbe3412 "  # ESP=56780180, EBP=1234BEEF
    "c8080000 c9 "                # ENTER 8,0 / LEAVE
    "c8000000 c9 "                # ENTER 0,0 / LEAVE
    "c8050001 c9 ebfe"            # ENTER 5,1 / LEAVE
).ljust(0x80, b"\xa5")


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")
@pytest.mark.parametrize("real_mode", [False, True])
def test_paired_enter_leave(tmp_path, real_mode):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "FRAME.COM"
    path.write_bytes(PROGRAM)
    with Project.create(tmp_path / "frame.fdb", path, image="com") as project:
        project.analyze()
        trials = []
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust,
                                  real_mode=real_mode and rust) as d:
                view = "instruction" if rust else "static"
                saved = d.breakpoint("1000:017e", length=2, access="rw", view=view)
                link = d.breakpoint("1000:017c", length=2, access="rw", view=view)
                if rust:
                    assert d.registers()["native_cpu_mode"] == ("real" if real_mode else "v86")
                    d.breakpoint("1000:0176", length=6, access="rw", view=view)
                observed = []
                for name, ip, sp, bp, old in (
                    ("ENTER", 0x110, 0x176, 0x17e, "a5a5"),
                    ("LEAVE", 0x111, 0x180, 0xbeef, "efbe"),
                    ("ENTER", 0x115, 0x17e, 0x17e, "efbe"),
                    ("LEAVE", 0x116, 0x180, 0xbeef, "efbe"),
                    ("ENTER", 0x11a, 0x177, 0x17e, "efbe"),
                    ("LEAVE", 0x11b, 0x180, 0xbeef, "efbe"),
                ):
                    result = d.run(timeout_ms=5000)
                    assert result["outcome"] == "breakpoint"
                    regs = d.registers()
                    values = (int(regs["ip"], 16), int(regs["general"]["esp"], 16),
                              int(regs["general"]["ebp"], 16), d.memory("1000:0176", length=10)["hex"])
                    pointer = "7e01" if ip >= 0x11a else "a5a5"
                    assert values == (ip, 0x56780000 | sp, 0x12340000 | bp, "a5" * 6 + pointer + "efbe")
                    observed.append(values)
                    if rust:
                        reason = result["stop_reason"]
                        matches = {saved["breakpoint_id"]: [0]}
                        if ip == 0x11a:
                            matches[link["breakpoint_id"]] = [1]
                            extra = reason["data_accesses"][1]
                            assert (extra["segment"], extra["offset"], extra["length"], extra["access"],
                                    extra["before_hex"], extra["after_hex"]) == ("ss", 0x17c, 2, "w", "a5a5", "7e01")
                        assert reason["matched_operand_indices"] == matches
                        assert len(reason["data_accesses"]) == len(matches)
                        operand = reason["data_accesses"][0]
                        assert (operand["mnemonic"], operand["segment"], operand["offset"],
                                operand["length"]) == (name, "ss", 0x17e, 2)
                        assert operand["access"] == ("w" if name == "ENTER" else "r")
                        assert operand["before_hex"] == old and operand["after_hex"] == "efbe"
                        assert operand["changed"] == (old != "efbe")
                        assert operand["eflags_before"] == operand["eflags_after"]
                        assert result["stop"]["native_fetch"] and not operand["hardware_bus_observed"]
                        assert int(result["stop"]["resume_pc"]["offset"], 16) == ip
                trials.append(observed)
        assert trials[0] == trials[1]


def _prepare(code, sp=0x180, ss=0x1000):
    data = bytes.fromhex(code)
    regs = dict(esp=0x56780000 | sp, ebp=0x1234beef, ss=ss, eip=0x100, eflags=0x246)
    cache = dict(selector=f"{ss:04X}", base=f"{ss * 16:08X}", attr="0093", limit="0000FFFF")
    raw = dict(system=dict(mode="real", segments=dict(ss=cache)))
    return ix.Decoder(16, data, ip=regs["eip"]).decode(), data, regs, raw


@pytest.mark.parametrize("code,sp", [
    ("c8000000", 1), ("c8000001", 3), ("c8080000", 9), ("c8080001", 11), ("c8ffff00", 0xffff),
])
def test_enter_rejects_wrap_before_any_read(code, sp):
    with pytest.raises(UnqualifiedBoundary, match="wrap"):
        frame_plan(None, *_prepare(code, sp))


@pytest.mark.parametrize("ss,sp", [(0x9fff, 17), (0x004f, 23)])
def test_enter_keeps_pushes_and_locals_in_conventional_memory(ss, sp):
    # The second case has safe push addresses but locals overlap BIOS data.
    with pytest.raises(UnqualifiedBoundary, match="conventional RAM"):
        frame_plan(None, *_prepare("c8080001", sp, ss))


@pytest.mark.parametrize("key,value", [
    ("attr", "4093"), ("selector", "2000"), ("limit", "FFFFFFFF"), ("base", "00010001"),
])
def test_enter_requires_verified_16_bit_ss(key, value):
    args = _prepare("c8080000")
    args[-1]["system"]["segments"]["ss"][key] = value
    with pytest.raises(UnqualifiedBoundary, match="segment"):
        frame_plan(None, *args)


@pytest.mark.parametrize("code", ["66c8080000", "67c8080000", "2ec8080000", "f3c8080000",
                                  "c8080002", "c808001f", "c8080020", "c80800ff"])
def test_enter_rejects_prefixes_and_other_nesting_bytes(code):
    with pytest.raises(UnqualifiedBoundary, match="Unsupported"):
        frame_plan(None, *_prepare(code))


@pytest.mark.parametrize("machine", [bytes.fromhex(code + " ebfe") for code in (
    "c8080002", "c8ffff00", "66c8080000",
)], indirect=True, ids=["ancestor-copy", "local-wrap", "wide-enter"])
def test_enter_refusal_preserves_stopped_guest(machine):
    machine.breakpoint("1000:0100", access="rw", view="instruction")
    before = machine.status()
    regs = machine.registers()
    with pytest.raises(UnqualifiedBoundary):
        machine.run(timeout_ms=5000)
    after = machine.status()
    assert after["paused"]
    for key in ("state_seq", "stop_seq", "icount", "cs_ip"):
        assert after[key] == before[key]
    assert machine.registers()["general"] == regs["general"]


@pytest.mark.parametrize("machine", [PROGRAM], indirect=True, ids=["frame"])
def test_layered_enter_keeps_instruction_ram_and_reports_both_writes(machine):
    # Substitute the first ENTER before its dispatch. The subsequent LEAVE
    # must pop the original BP, skipping the extra link and local space.
    machine.step(2)
    machine.layer_patch("frame link", "1000:010c", kind="execute",
                        expected_hex="c8080000", data_hex="c8050001")
    point = machine.breakpoint("1000:017c", length=4, access="rw", view="layered")
    enter = machine.run(timeout_ms=5000)
    assert enter["stop_reason"]["matched_operand_indices"] == {point["breakpoint_id"]: [0, 1]}
    assert enter["native_steps"] == 0 and not enter["stop"]["native_fetch"]
    assert enter["substitutions"][0]["guest_ram_bytes_written"] == 4
    assert machine.memory("1000:010c", length=4)["hex"] == "c8080000"
    assert machine.memory("1000:0177", length=9)["hex"] == "a5" * 5 + "7e01efbe"
    leave = machine.run(timeout_ms=5000)
    assert leave["native_steps"] == 1 and leave["stop"]["native_fetch"]
    assert leave["stop_reason"]["data_access"]["mnemonic"] == "LEAVE"
    regs = machine.registers()["general"]
    assert (int(regs["esp"], 16), int(regs["ebp"], 16)) == (0x56780180, 0x1234beef)
