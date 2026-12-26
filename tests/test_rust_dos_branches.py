"""Verify native register-only branch paths before a qualified access."""
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_boundary import UnqualifiedBoundary
from test_rust_dos_access import machine as machine


LOOP = bytes.fromhex("b90300 40 e2fd e302 cd20 3d0300 7501 90 0f840200 cd20 eb02 cd20 a34001 ebfe")


@pytest.mark.parametrize("machine", [LOOP.ljust(0x42, b"\0")], indirect=True)
def test_access_through_counted_loop_and_conditional_jumps(machine):
    point = machine.breakpoint("1000:0140", access="w", length=2, view="instruction")
    hit = machine.run(timeout_ms=10000)
    assert hit["outcome"] == "breakpoint"
    assert hit["steps"] == 14 and hit["breakpoint_id"] == point["breakpoint_id"]
    assert hit["stop_reason"]["data_access"]["after_hex"] == "0300"
    assert machine.registers()["cx"] == "0000"


@pytest.mark.parametrize("machine", [
    bytes.fromhex(instruction + " ebfe") for instruction in (
        "eb 7f", "e8 00 01", "c3", "66 e9 00 00 00 00", "ff e0", "67 e2 fd",
    )
], indirect=True)
def test_refuse_unmapped_or_unqualified_control_before_execution(machine):
    machine.breakpoint("1000:0100", access="r")
    before = machine.status()
    with pytest.raises(UnqualifiedBoundary):
        machine.run()
    assert machine.status()["icount"] == before["icount"]


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires RUST_DOS_BIN and FDISBULL_DOSBOX")
def test_paired_arithmetic_accesses_after_branches(tmp_path):
    game = tmp_path / "guest"
    game.mkdir()
    path = game / "BRANCH.COM"
    # After looping, store 3, compare 3, add -1, AND with all ones, then increment.
    ops = bytes.fromhex("833e400103 83064001ff 83264001ff ff064001 ebfe")
    path.write_bytes((LOOP[:-2] + ops).ljust(0x42, b"\0"))
    with Project.create(tmp_path / "paired.fdb", path, image="com") as project:
        project.analyze()
        trials = []
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            executable = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(executable, game, backend=backend, deterministic=rust) as d:
                d.breakpoint("1000:0140", access="rw", view="instruction" if rust else "static")
                observations = []
                for _ in range(5):
                    stop = d.run(timeout_ms=10000)
                    assert stop["outcome"] == "breakpoint"
                    regs = d.registers()
                    observations.append((int(regs["instruction_pointer"], 16),
                                         int(regs["general"]["eax"], 16) & 0xffff,
                                         d.memory("1000:0140", length=2)["hex"]))
                trials.append(observations)
        assert trials[0] == trials[1]
        assert [data for ip, ax, data in trials[0]] == ["0300", "0300", "0200", "0200", "0300"]
